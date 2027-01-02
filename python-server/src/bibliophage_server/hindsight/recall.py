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
class RecallHit:
    """A recall hit resolved to an owning python-server document."""

    document_id: str
    chunk_text: str
    chunk_id: str | None
    document_name: str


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

            hits.append(
                RecallHit(
                    document_id=document_id,
                    chunk_text=chunk_text,
                    chunk_id=chunk_id,
                    document_name=doc["title"],
                ),
            )

        # Local bibliophage-side cap: keep the first max_hits (highest-ranked,
        # since Hindsight returns ranked) and count the trimmed remainder.
        if self._max_hits is not None and len(hits) > self._max_hits:
            drops[DROP_OVER_MAX_HITS] = len(hits) - self._max_hits
            hits = hits[: self._max_hits]

        return RecallOutcome(hits=hits, drops=drops)
