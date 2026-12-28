"""LLM access module for Bibliophage.

Provides LLM operations over context documents.
Uses LangChain's ChatOpenAI against llama-server's OpenAI-compatible API.
The served model id is taken from config ([inference].model_name); it must
match what llama-server reports at GET /v1/models for the served GGUF.
"""

import logging
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from bibliophage_server.config import get_settings

logger = logging.getLogger(__name__)

# Singleton instance
_llm_client: "LLMClient | None" = None

# llama-server ignores the key unless started with --api-key, but the OpenAI
# SDK requires a non-empty value.
_DUMMY_API_KEY = "sk-no-key-required"


@dataclass
class DocumentContext:
    """Represents a document with its content and metadata for LLM context."""

    content: str
    name: str
    id: str


class LLMClient:
    """Singleton LLM client with context-aware operations.

    The ChatOpenAI build is deferred until first use so that merely
    constructing the client (which happens at module import when the services
    are wired up) does no work
    """

    def __init__(self) -> None:
        """Store settings; defer the ChatOpenAI build to first use."""
        settings = get_settings()
        self._base_url = settings.inference.base_url
        self._model = settings.inference.model_name
        self._temperature = settings.inference.temperature
        self._max_tokens = settings.inference.max_tokens
        self._timeout = settings.inference.timeout
        self._chat_model: ChatOpenAI | None = None

    def ensure_ready(self) -> None:
        """Build the chat model from config (idempotent, no network call)."""
        if self._chat_model is not None:
            return
        self._chat_model = ChatOpenAI(
            base_url=self._base_url,
            api_key=_DUMMY_API_KEY,
            model=self._model,
            temperature=self._temperature,
            max_tokens=self._max_tokens,
            timeout=self._timeout,
        )
        logger.info(
            "Initialised LLM client: %s with model %s",
            self._base_url,
            self._model,
        )

    @property
    def model(self) -> str:
        """The configured model id."""
        return self._model

    @property
    def chat_model(self) -> ChatOpenAI:
        """The ChatOpenAI instance (built on first access)."""
        self.ensure_ready()
        assert self._chat_model is not None  # noqa: S101 - set by ensure_ready
        return self._chat_model

    def _build_context_prompt(
        self,
        documents: list[DocumentContext],
    ) -> str:
        """Build a formatted context string from documents.

        Args:
            documents: List of document contexts, presented in the order given

        Returns:
            Formatted context string with source attribution

        """
        context_parts = []
        for doc in documents:
            # Format each document with clear source attribution
            context_parts.append(
                f"--- Source: {doc.name} ---\n{doc.content}\n",
            )

        return "\n".join(context_parts)

    async def generate_content(
        self,
        prompt: str,
        context_documents: list[DocumentContext],
        system_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Generate new content based on context documents.

        Args:
            prompt: User's generation request
            context_documents: List of source documents for context
            system_prompt: Optional system prompt override

        Returns:
            Dict with 'content' (generated text) and 'metadata' (model info, etc.)

        """
        try:
            # Build context from documents
            context = self._build_context_prompt(context_documents)

            # Default system prompt
            if system_prompt is None:
                system_prompt = (
                    "You are a creative assistant for tabletop RPG content generation. "
                    "Use the provided context documents to generate new content. "
                    "Be consistent with established lore and rules."
                )

            # Construct messages
            messages = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=f"Context:\n{context}\n\nRequest: {prompt}"),
            ]

            # Generate
            response = await self.chat_model.ainvoke(messages)

            logger.info("Generated content for prompt: %s...", prompt[:50])

            return {
                "content": response.content,
                "metadata": {
                    "model": self.model,
                    "source_documents": [doc.id for doc in context_documents],
                },
            }

        except Exception:
            logger.exception("Error generating content")
            raise

    async def summarise(
        self,
        content: str,
        max_length: int | None = None,
        style: str = "concise",
    ) -> dict[str, Any]:
        """Summarise text content.

        Args:
            content: Text to summarise
            max_length: Optional max length in words
            style: Summary style ('concise', 'detailed', 'bullet_points')

        Returns:
            Dict with 'summary' text and 'metadata'

        """
        try:
            # Build style-specific prompt
            style_instructions = {
                "concise": "Provide a brief, concise summary.",
                "detailed": "Provide a detailed summary covering key points.",
                "bullet_points": "Provide a summary as bullet points of key information.",
            }

            instruction = style_instructions.get(style, style_instructions["concise"])

            if max_length:
                instruction += f" Keep it under {max_length} words."

            messages = [
                SystemMessage(
                    content="You are a helpful assistant that summarises text.",
                ),
                HumanMessage(content=f"{instruction}\n\nText to summarise:\n{content}"),
            ]

            response = await self.chat_model.ainvoke(messages)

            logger.info(
                "Summarised content (%d chars -> %d chars)",
                len(content),
                len(response.content),
            )

            return {
                "summary": response.content,
                "metadata": {
                    "model": self.model,
                    "style": style,
                    "original_length": len(content),
                },
            }

        except Exception:
            logger.exception("Error summarizing content")
            raise

    async def query_with_context(
        self,
        question: str,
        context_documents: list[DocumentContext],
        system_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Answer a question using context documents (RAG-style).

        Args:
            question: User's question
            context_documents: Relevant documents to draw answers from
            system_prompt: Optional system prompt override

        Returns:
            Dict with 'answer' and 'metadata' (including source document IDs)

        """
        try:
            # Build context
            context = self._build_context_prompt(context_documents)

            # Default system prompt for Q&A
            if system_prompt is None:
                system_prompt = (
                    "You are a knowledgeable assistant for tabletop RPG questions. "
                    "If the context does not contain enough or incomplete information, say so clearly."
                )

            messages = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=f"Context:\n{context}\n\nQuestion: {question}"),
            ]

            response = await self.chat_model.ainvoke(messages)

            logger.info("Answered query: %s...", question[:50])

            return {
                "answer": response.content,
                "metadata": {
                    "model": self.model,
                    "source_documents": [
                        {
                            "id": doc.id,
                            "name": doc.name,
                        }
                        for doc in context_documents
                    ],
                },
            }

        except Exception:
            logger.exception("Error answering query")
            raise


def get_llm_client() -> LLMClient:
    """Get singleton LLM client instance."""
    global _llm_client  # noqa: PLW0603
    if _llm_client is None:
        _llm_client = LLMClient()
    return _llm_client
