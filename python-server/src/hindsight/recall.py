"""Recall adapter: query the Hindsight sidecar and map hits back to documents.

Each recall hit is resolved to the owning python-server document by its
`document_id`. A hit whose document no longer exists in the python-server is
dropped (the index is a mirror and may lag a delete). The
adapter returns `RecallHit`s; the chat path maps those to its own
`RetrievedChunkInfo`, so this module does not have to import chat
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecallHit:
    """A recall hit resolved to an owning python-server document."""

    document_id: str
    chunk_text: str
    chunk_id: str | None
    document_name: str


class HindsightRecallAdapter:
    """Runs Hindsight recall and maps results to owning documents."""

    def __init__(self, client, db) -> None:
        self._client = client
        self._db = db

    async def recall(self, query: str) -> list[RecallHit]:
        """Query recall with verbatim chunks and resolve each hit to a doc.

        Raises whatever the underlying client raises (e.g. an unreachable
        sidecar); the caller decides whether to fall back.
        """
        response = await self._client.recall(query, include_chunks=True)
        chunks = getattr(response, "chunks", None) or {}

        hits: list[RecallHit] = []
        for result in response.results:
            document_id = getattr(result, "document_id", None)
            if not document_id:
                continue
            doc = await self._db.get_document_by_id(document_id)
            if not doc:
                # Mirror lags an authoritative delete; drop the orphan hit.
                logger.debug(
                    "Dropping recall hit for missing document %s",
                    document_id,
                )
                continue

            # Prefer the verbatim chunk text (chunks mode); fall back to the
            # result's own text if the chunk map lacks the id.
            chunk_id = getattr(result, "chunk_id", None)
            chunk_data = chunks.get(chunk_id) if chunk_id else None
            chunk_text = (
                chunk_data.text
                if chunk_data is not None
                else getattr(result, "text", "")
            )

            hits.append(
                RecallHit(
                    document_id=document_id,
                    chunk_text=chunk_text,
                    chunk_id=chunk_id,
                    document_name=doc["title"],
                ),
            )
        return hits
