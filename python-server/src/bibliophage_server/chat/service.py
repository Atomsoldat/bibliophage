"""Chat service implementation for Bibliophage.

Provides streaming LLM chat with document context awareness.
Uses LangChain's streaming API for token-by-token responses.
"""

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from bibliophage.v1alpha3 import chat_pb2 as api
from bibliophage_server.chat.llm_access import DocumentContext, get_llm_client
from bibliophage_server.config import get_settings
from bibliophage_server.db.postgres_db import get_postgres_db
from bibliophage_server.embeddings.model import embed_query
from bibliophage_server.hindsight.client import HindsightClientWrapper
from bibliophage_server.hindsight.recall import HindsightRecallAdapter, RecallScores

logger = logging.getLogger(__name__)

# Default number of chunks to retrieve via vector search
DEFAULT_RETRIEVAL_TOP_K = 5


@dataclass
class RetrievedChunkInfo:
    """Information about a chunk retrieved via vector search.

    The surface-recall-transparency detail fields (scores, tags, document_type,
    is_memory, why_matched) are populated only on the Hindsight recall path; the
    pgvector fallback leaves them at their empty defaults, which renders as the
    minimal view.
    """

    chunk_id: str
    document_id: str
    document_name: str
    content: str
    similarity: float
    scores: RecallScores | None = None
    tags: list[dict[str, Any]] = dataclass_field(default_factory=list)
    document_type: str | None = None
    is_memory: bool = False
    why_matched: str | None = None


class ChatServiceImplementation:
    """Implementation of ChatService with streaming support."""

    def __init__(self) -> None:
        """Initialise the chat service with database and LLM client."""
        self.db = get_postgres_db()
        self.llm = get_llm_client()
        # Hindsight recall is an opt-in alternative retrieval source. The
        # adapter is only built when the sidecar is enabled; chat_retrieval
        # then decides whether it is actually used (vs search_similar).
        self._hindsight_config = get_settings().hindsight
        self._recall_adapter: HindsightRecallAdapter | None = None
        # the chat path retains each completed turn as conversation
        # memory via this client  if set to `enabled`. Built only when the
        # sidecar is enabled; None means chat-memory retention is off.
        self._chat_memory_client: HindsightClientWrapper | None = None
        if self._hindsight_config.enabled:
            self._recall_adapter = HindsightRecallAdapter(
                HindsightClientWrapper(self._hindsight_config),
                self.db,
                max_hits=self._hindsight_config.recall.local.max_hits,
            )
            self._chat_memory_client = HindsightClientWrapper(self._hindsight_config)
        logger.info("Chat service initialised")

    async def stream_chat(
        self,
        request: api.ChatRequest,
        # TODO: Find actual Connect RPC context type and add type hint
        # Disables: ANN001 (missing type annotation), ARG002 (unused argument)
        ctx,
    ) -> AsyncIterator[api.ChatResponseChunk]:
        """Stream chat responses token-by-token using LangChain's astream.

        This is a server-streaming RPC that yields ChatResponseChunk messages
        as the LLM generates tokens.
        """
        logger.info("Received StreamChat request: %s...", request.message[:50])

        try:
            # Retrieve context documents if provided
            context_documents = []
            if request.context_document_ids:
                context_documents = await self._fetch_context_documents(
                    request.context_document_ids,
                )

            # Perform vector search if auto-retrieval is enabled (default: True)
            retrieved_chunks: list[RetrievedChunkInfo] = []
            dropped_hits: dict[str, int] = {}
            enable_auto_retrieval = (
                request.enable_auto_retrieval
                if request.HasField("enable_auto_retrieval")
                else True
            )
            if enable_auto_retrieval:
                top_k = (
                    request.retrieval_top_k
                    if request.HasField("retrieval_top_k")
                    else DEFAULT_RETRIEVAL_TOP_K
                )
                retrieved_chunks, dropped_hits = await self._retrieve_chunks(
                    query=request.message,
                    top_k=top_k,
                )
                logger.info(
                    "Retrieved %d chunks via vector search", len(retrieved_chunks)
                )

            # Send metadata chunk first (before tokens)
            metadata_chunk = self._build_metadata_chunk(
                context_documents, retrieved_chunks, dropped_hits
            )
            yield metadata_chunk

            # Build messages for LLM (system + history + user message)
            messages = self._build_llm_messages(
                user_message=request.message,
                context_documents=context_documents,
                retrieved_chunks=retrieved_chunks,
                conversation_history=request.conversation_history,
                system_prompt=(
                    request.system_prompt if request.HasField("system_prompt") else None
                ),
            )

            # Stream tokens from LLM using astream. We both accumulate each
            # token (to retain the full reply as memory after DONE) and yield
            # it; the loop can't be a comprehension because it also yields.
            assistant_reply_parts: list[str] = []
            async for chunk in self.llm.chat_model.astream(messages):
                # LangChain types message content as str | list; chat tokens
                # are text, so coerce to str for both the retained memory and
                # the (string) proto field.
                token_text = str(chunk.content)
                assistant_reply_parts.append(token_text)
                token_chunk = api.ChatResponseChunk(
                    type=api.TOKEN,
                    content=token_text,
                )
                yield token_chunk

            # Send completion chunk
            done_chunk = api.ChatResponseChunk(
                type=api.DONE,
                content="",
            )
            yield done_chunk

            logger.info("Chat streaming completed successfully")

            # Retain this turn as conversation memory, after the
            # response has completed. any failure is logged and
            # swallowed
            await self._retain_chat_turn(
                user_message=request.message,
                assistant_reply="".join(assistant_reply_parts),
            )

        except Exception:
            logger.exception("Error during chat streaming")
            error_chunk = api.ChatResponseChunk(
                type=api.ERROR,
                content="An error occurred while generating the response.",
            )
            yield error_chunk

    async def _retain_chat_turn(
        self,
        *,
        user_message: str,
        assistant_reply: str,
    ) -> None:
        """Retain one completed chat turn as conversation memory.

        One memory per turn: the user message and assistant reply are stored
        together. No-op when the sidecar is disabled (the client is None).

        TODO(review): one-memory-per-turn (user+assistant combined) and the
        plain-text framing below are a first cut; revisit later 
        """
        if self._chat_memory_client is None:
            return
        content = f"User: {user_message}\nAssistant: {assistant_reply}"
        try:
            await self._chat_memory_client.retain_chat_turn(content)
        except Exception:
            logger.warning(
                "Hindsight chat-memory retain failed; the chat response "
                "completed normally. This turn was not stored as memory.",
                exc_info=True,
            )

    async def _fetch_context_documents(
        self,
        document_ids: list[str],
    ) -> list[DocumentContext]:
        """Fetch and convert documents to DocumentContext format."""
        context_documents = []

        for doc_id in document_ids:
            doc_data = await self.db.get_document_by_id(doc_id)
            if not doc_data:
                logger.warning("Document %s not found in database", doc_id)
                continue

            context_documents.append(
                DocumentContext(
                    id=str(doc_data["document_id"]),
                    name=doc_data["title"],
                    content=doc_data["content"],
                ),
            )

        return context_documents

    async def _retrieve_chunks(
        self,
        query: str,
        top_k: int,
    ) -> tuple[list[RetrievedChunkInfo], dict[str, int]]:
        """Select the retrieval source and return (chunks, drop-counts).

        When Hindsight recall is the configured source, query it and map its
        hits (with inspection detail) to RetrievedChunkInfo, returning its
        per-reason drop counts; on any failure (e.g. unreachable sidecar) fall
        back to the existing pgvector search_similar. When not selected, use
        search_similar directly (the default-safe path). The fallback path
        reports no drops (empty dict), which renders as the minimal view.
        """
        if self._hindsight_config.chat_retrieval and self._recall_adapter is not None:
            try:
                outcome = await self._recall_adapter.recall(query)
            except Exception:
                logger.warning(
                    "Hindsight recall failed; falling back to pgvector search_similar.",
                    exc_info=True,
                )
            else:
                chunks = [
                    RetrievedChunkInfo(
                        chunk_id=hit.chunk_id or "",
                        document_id=hit.document_id,
                        document_name=hit.document_name,
                        content=hit.chunk_text,
                        # Hindsight uses its own fused scoring; the legacy
                        # `similarity` stays a neutral 0.0 — the real per-stage
                        # scores ride on `scores` below.
                        similarity=0.0,
                        scores=hit.scores,
                        tags=hit.tags,
                        document_type=hit.document_type,
                        is_memory=hit.is_memory,
                        why_matched=hit.why_matched,
                    )
                    for hit in outcome
                ]
                return chunks, dict(outcome.drops)
        fallback = await self._fetch_retrieved_chunks(query=query, top_k=top_k)
        return fallback, {}

    async def _fetch_retrieved_chunks(
        self,
        query: str,
        top_k: int,
    ) -> list[RetrievedChunkInfo]:
        """Perform vector search and enrich results with document names."""
        try:
            query_embedding = embed_query(query)
            search_results = await self.db.search_similar(
                query_embedding=query_embedding,
                top_k=top_k,
            )
        except Exception:
            logger.exception("Vector search failed")
            return []

        # Enrich with document names
        # TODO: N+1 query — we do one extra get_document_by_id round-trip per
        # search result just to fetch the document title. For a chat with
        # top_k=10 that's 11 DB calls instead of 1. Replace with a dedicated
        # postgres_db.search_similar_with_titles that JOINs document_chunks
        # against documents and returns the title in the same row, so this
        # loop becomes a straight copy with no further DB I/O.
        retrieved_chunks: list[RetrievedChunkInfo] = []
        for result in search_results:
            doc_id = result["document_id"]
            doc_data = await self.db.get_document_by_id(doc_id)
            doc_name = doc_data["title"] if doc_data else "Unknown Document"

            retrieved_chunks.append(
                RetrievedChunkInfo(
                    chunk_id=result["chunk_id"],
                    document_id=doc_id,
                    document_name=doc_name,
                    content=result["content"],
                    similarity=result["similarity"],
                ),
            )

        return retrieved_chunks

    def _build_metadata_chunk(
        self,
        context_documents: list[DocumentContext],
        retrieved_chunks: list[RetrievedChunkInfo],
        dropped_hits: dict[str, int] | None = None,
    ) -> api.ChatResponseChunk:
        """Build metadata chunk with context document and retrieved chunk info.

        Populates the surface-recall-transparency fields (per-hit scores/tags/
        why-matched + the drop summary) when present; a chunk that lacks them
        (pgvector fallback) renders with only the legacy fields, and an empty
        `dropped_hits` yields no drop summary.
        """
        metadata = api.ChunkMetadata(
            model=self.llm.model,
            context_documents=[
                api.ContextDocumentInfo(
                    id=doc.id,
                    name=doc.name,
                )
                for doc in context_documents
            ],
            retrieved_chunks=[
                self._build_retrieved_chunk(chunk) for chunk in retrieved_chunks
            ],
            dropped_hits=[
                api.DroppedHitSummary(reason=reason, count=count)
                for reason, count in (dropped_hits or {}).items()
            ],
        )

        return api.ChatResponseChunk(
            type=api.METADATA,
            content="",
            metadata=metadata,
        )

    @staticmethod
    def _build_retrieved_chunk(chunk: RetrievedChunkInfo) -> api.RetrievedChunk:
        """Map one RetrievedChunkInfo to the proto, setting optional detail
        fields only when present so absent detail stays unset (minimal view).
        """
        rc = api.RetrievedChunk(
            chunk_id=chunk.chunk_id,
            document_id=chunk.document_id,
            document_name=chunk.document_name,
            content=chunk.content,
            similarity=chunk.similarity,
        )
        if chunk.scores is not None:
            s = chunk.scores
            if s.final is not None:
                rc.score_final = s.final
            if s.reranker is not None:
                rc.score_reranker = s.reranker
            if s.semantic is not None:
                rc.score_semantic = s.semantic
            if s.keyword is not None:
                rc.score_keyword = s.keyword
        if chunk.why_matched is not None:
            rc.why_matched = chunk.why_matched
        if chunk.document_type is not None:
            rc.document_type = chunk.document_type
        # is_memory is only meaningful on the recall path; set it for recall
        # hits (memory or document), leave unset for fallback chunks.
        if chunk.is_memory or chunk.scores is not None:
            rc.is_memory = chunk.is_memory
        for tag in chunk.tags:
            rc.document_tags.append(
                api.RetrievedChunkTag(
                    name=tag.get("name", ""),
                    values=list(tag.get("values", [])),
                ),
            )
        return rc

    def _build_llm_messages(
        self,
        user_message: str,
        context_documents: list[DocumentContext],
        retrieved_chunks: list[RetrievedChunkInfo],
        conversation_history: list[api.ChatMessage],
        system_prompt: str | None,
    ) -> list:
        """Build LangChain message list with context and history."""
        messages = []

        # System prompt with context
        if system_prompt is None:
            system_prompt = (
                "You are a knowledgeable assistent for tabletop RPG questions. "
                "If the context does not contain enough or incomplete information, say so clearly."
            )

        # Add context documents to system prompt (selected documents section)
        if context_documents:
            context_text = self.llm._build_context_prompt(context_documents)
            system_prompt += f"\n\n=== SELECTED DOCUMENTS ===\n{context_text}"

        # Add retrieved chunks (auto-retrieved excerpts section)
        if retrieved_chunks:
            excerpts = []
            for chunk in retrieved_chunks:
                if chunk.is_memory:
                    # Memory hits are not documents; frame them as remembered
                    # context so the model treats them as known facts.
                    header = "--- Remembered from earlier ---"
                else:
                    header = f"--- From: {chunk.document_name} ---"
                excerpts.append(f"{header}\n{chunk.content}")
            system_prompt += (
                "\n\n=== RELEVANT EXCERPTS (Auto-Retrieved) ===\n"
                + "\n\n".join(excerpts)
            )

        messages.append(SystemMessage(content=system_prompt))

        # Add conversation history
        message_types = {"user": HumanMessage, "assistant": AIMessage}
        for msg in conversation_history:
            if msg.role in message_types:
                messages.append(message_types[msg.role](content=msg.content))

        # Add current user message
        messages.append(HumanMessage(content=user_message))

        return messages
