"""Reindex: replay all python-server documents into the sidecar.

Hindsight holds nothing authoritative, this is the recovery path
after a dropped mirror or a purged bank  not a data migration. It ensures
the bank exists, pages through every document in the python-server store, and
retains each under its own `document_id`. Safe to run against an empty bank.

Note: This function does not delete orphans on the hindsight side
"""

from __future__ import annotations

import logging

from bibliophage_server.config import HindsightConfig

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 100


def _document_type_from_db_tags(tags) -> str | None:
    """Pull the ``document_type`` value out of DB-shaped tags.

    DB rows carry tags as ``[{"name": str, "values": [str, ...]}]`` (plain
    strings, unlike the proto tag objects the live mirror hook sees), so this
    is a separate extractor from ``mirror.document_type_from_tags``.
    """
    for tag in tags or []:
        if tag.get("name") == "document_type" and tag.get("values"):
            return tag["values"][0]
    return None


async def reindex(
    client,
    db,
    config: HindsightConfig,
    page_size: int = _DEFAULT_PAGE_SIZE,
) -> int:
    """Mirror every current python-server document into Hindsight.

    Each document is retained under the strategy its ``document_type`` tag maps
    to (same mapping the live mirror uses), so a rebuilt bank gets the same
    per-type treatment — canon verbatim, notes distilled — as incremental
    mirroring. Returns the number of documents retained.
    """
    await client.ensure_bank()

    retained = 0
    page_number = 0
    while True:
        documents, total = await db.search_documents(
            page_size=page_size,
            page_number=page_number,
        )
        if not documents:
            break
        for row in documents:
            doc_type = _document_type_from_db_tags(row.get("tags"))
            strategy, _mode, _obs = config.strategy_for(doc_type)
            await client.retain(
                row["document_id"],
                row["content"],
                strategy=strategy,
            )
            retained += 1
        page_number += 1
        if retained >= total:
            break

    logger.info("Reindex complete: %d document(s) mirrored into Hindsight", retained)
    return retained
