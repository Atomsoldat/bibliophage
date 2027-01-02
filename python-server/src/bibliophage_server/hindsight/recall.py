"""Recall adapter: query the Hindsight sidecar and map hits back to documents.

Each recall hit is resolved to the owning python-server document by its
`document_id`. A hit whose document no longer exists in the python-server is
dropped (the index is a mirror and may lag a delete). The
adapter returns `RecallHit`s; the chat path maps those to its own
`RetrievedChunkInfo`, so this module does not have to import chat
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from bibliophage_server.hindsight.reindex import _document_type_from_db_tags

logger = logging.getLogger(__name__)

# Chat conversation memories are keyed by a synthesized id with
# this prefix. They are not owned by any python-server document, so they are
# recognized here by id shape and kept without a DB lookup, while genuine
# deleted-document orphans (non-chat ids absent from the DB) are still dropped.
_CHAT_MEMORY_ID_PREFIX = "chat:"
_CHAT_MEMORY_DOCUMENT_NAME = "Conversation memory"

# Fixed drop-reason keys (tune-hindsight-recall). surface-recall-transparency
# relies on this set. Only the drops the adapter performs itself are counted
# here; server-side drops Hindsight applies before returning are not observable.
DROP_OVER_MAX_HITS = "over_max_hits"
DROP_MISSING_DOCUMENT = "missing_document"


@dataclass(frozen=True)
class RecallScores:
    """Per-stage recall scores for one hit (surface-recall-transparency).

    `final` is the ranking value; the arm scores are present only for the arm
    that surfaced the hit. Mirrors the installed client's `RecallScores`
    (`hindsight_client_api.models.recall_result`) but is our own stable shape so
    the adapter does not leak the client type to the chat layer.
    """

    final: float | None = None
    reranker: float | None = None
    semantic: float | None = None
    keyword: float | None = None


def _scores_from(result: Any) -> RecallScores | None:
    """Copy the result's scores into our shape, or None if it has none."""
    raw = getattr(result, "scores", None)
    if raw is None:
        return None
    return RecallScores(
        final=getattr(raw, "final", None),
        reranker=getattr(raw, "reranker", None),
        semantic=getattr(raw, "semantic", None),
        keyword=getattr(raw, "keyword", None),
    )


def _why_matched(scores: RecallScores | None) -> str | None:
    """Derive a short why-matched note from which scores are present.

    No extra Hindsight call — purely a reading of the score shape. Returns None
    when there is nothing to say (no scores at all).
    """
    if scores is None:
        return None
    parts: list[str] = []
    if scores.semantic is not None:
        parts.append("matched on meaning")
    if scores.keyword is not None:
        parts.append("matched on keywords")
    # Reranker present (and no arm note) -> it survived reranking; mention rank.
    if scores.reranker is not None and not parts:
        parts.append("top-ranked by reranker")
    if not parts:
        return None
    return "; ".join(parts)


@dataclass(frozen=True)
class RecallHit:
    """A recall hit resolved to an owning python-server document.

    The surface-recall-transparency fields (`scores`, `tags`, `document_type`,
    `is_memory`, `why_matched`) are inspection detail; all are optional so a hit
    lacking them still carries its id/text/name.
    """

    document_id: str
    chunk_text: str
    chunk_id: str | None
    document_name: str
    scores: RecallScores | None = None
    # Owning document's enriched tags: [{"name": str, "values": [str, ...]}].
    # Empty for memory hits.
    tags: list[dict[str, Any]] = field(default_factory=list)
    document_type: str | None = None
    is_memory: bool = False
    why_matched: str | None = None


@dataclass(frozen=True)
class RecallOutcome:
    """Kept hits plus a per-reason drop count.

    Iterable over its hits so existing ``for hit in await recall(...)`` callers
    keep working unchanged; ``drops`` carries the accounting that
    surface-recall-transparency displays.
    """

    hits: list[RecallHit]
    drops: dict[str, int] = field(default_factory=dict)

    def __iter__(self) -> Iterator[RecallHit]:
        return iter(self.hits)

    def __len__(self) -> int:
        return len(self.hits)


class HindsightRecallAdapter:
    """Runs Hindsight recall and maps results to owning documents."""

    def __init__(self, client, db, max_hits: int | None = None) -> None:
        self._client = client
        self._db = db
        # bibliophage-side cap on kept hits (None = no cap). The only local
        # narrowing; score-flooring is Hindsight's min_scores, not ours.
        self._max_hits = max_hits

    async def recall(self, query: str) -> RecallOutcome:
        """Query recall with verbatim chunks and resolve each hit to a doc.

        Raises whatever the underlying client raises (e.g. an unreachable
        sidecar); the caller decides whether to fall back.
        """
        response = await self._client.recall(query, include_chunks=True)
        chunks = getattr(response, "chunks", None) or {}

        drops: dict[str, int] = {}
        hits: list[RecallHit] = []
        for result in response.results:
            document_id = getattr(result, "document_id", None)

            chunk_id = getattr(result, "chunk_id", None)
            chunk_data = chunks.get(chunk_id) if chunk_id else None
            chunk_text = (
                chunk_data.text
                if chunk_data is not None
                else getattr(result, "text", "")
            )
            scores = _scores_from(result)

            # Non-document memory: Hindsight's extracted facts / observations /
            # world memories have document_id = None (derived, not owned by any
            # one document), and chat conversation turns carry a synthesized
            # `chat:` id. Both are the memory layer and must be kept
            # without a DB lookup.
            if not document_id or document_id.startswith(_CHAT_MEMORY_ID_PREFIX):
                hits.append(
                    RecallHit(
                        document_id=document_id or "",
                        chunk_text=chunk_text,
                        chunk_id=chunk_id,
                        document_name=_CHAT_MEMORY_DOCUMENT_NAME,
                        scores=scores,
                        is_memory=True,
                        why_matched=_why_matched(scores),
                    ),
                )
                continue

            # A real python-server document id: resolve it, dropping only a
            # genuine orphan (mirror lagging an authoritative delete).
            doc = await self._db.get_document_by_id(document_id)
            if not doc:
                logger.debug(
                    "Dropping recall hit for missing document %s",
                    document_id,
                )
                drops[DROP_MISSING_DOCUMENT] = drops.get(DROP_MISSING_DOCUMENT, 0) + 1
                continue

            # Reuse the existing DB-tag extractor so document_type stays one
            # definition; the enriched tags list rides along as inspection data.
            doc_tags = doc.get("tags", []) or []
            hits.append(
                RecallHit(
                    document_id=document_id,
                    chunk_text=chunk_text,
                    chunk_id=chunk_id,
                    document_name=doc["title"],
                    scores=scores,
                    tags=doc_tags,
                    document_type=_document_type_from_db_tags(doc_tags),
                    is_memory=False,
                    why_matched=_why_matched(scores),
                ),
            )

        # Local bibliophage-side cap: keep the first max_hits (highest-ranked,
        # since Hindsight returns ranked) and count the trimmed remainder.
        if self._max_hits is not None and len(hits) > self._max_hits:
            drops[DROP_OVER_MAX_HITS] = len(hits) - self._max_hits
            hits = hits[: self._max_hits]

        return RecallOutcome(hits=hits, drops=drops)
