"""Mirror hook: propagate authoritative document writes/deletes to the sidecar.

Called AFTER the authoritative DB operation commits. Degrade-safe by design:
a mirror failure never fails the authoritative operation — it logs a
loud warning and is swallowed, leaving divergence repair to `reindex`. When
the sidecar is disabled by config, the mirror is a no-op that never touches
the client.
"""

from __future__ import annotations

import logging

from bibliophage_server.config import HindsightConfig
from bibliophage_server.hindsight.client import HindsightClientWrapper

logger = logging.getLogger(__name__)


def document_type_from_tags(tags) -> str | None:
    """Pull the ``document_type`` tag's first value out of a proto tag list.

    The python-server never classifies documents; the ``document_type`` tag is
    caller-supplied (see the ingestion-classification tests). This reads that
    tag so the mirror can map it to a retain strategy. Returns None when the
    tag is absent or valueless.
    """
    for tag in tags:
        if tag.name == "document_type" and len(tag.values) > 0:
            return tag.values[0].value
    return None


class HindsightMirror:
    """Propagates document writes/deletes to Hindsight, non-fatally."""

    def __init__(
        self,
        config: HindsightConfig,
        client: HindsightClientWrapper | None = None,
    ) -> None:
        self._config = config
        # The client is built lazily only when enabled, so a disabled mirror
        # never constructs (or imports) the Hindsight client.
        if client is not None:
            self._client: HindsightClientWrapper | None = client
        elif config.enabled:
            self._client = HindsightClientWrapper(config)
        else:
            self._client = None

    async def mirror_store(
        self,
        document_id: str,
        content: str,
        document_type: str | None = None,
    ) -> None:
        """Retain a stored/updated document under its python-server id.

        ``document_type`` (from the document's ``document_type`` tag) selects
        the Hindsight retain strategy — e.g. canonical rules vs. campaign notes
        — which in turn fixes the extraction mode and observation behavior.
        Unknown/absent types fall back to the configured default strategy.
        """
        if not self._config.enabled or self._client is None:
            return
        strategy, _mode, _obs = self._config.strategy_for(document_type)
        try:
            await self._client.retain(document_id, content, strategy=strategy)
        except Exception:
            # Non-fatal: the authoritative write already committed. Repair is
            # left to reindex (D5/D6).
            logger.warning(
                "Hindsight mirror retain failed for document %s; the "
                "authoritative write succeeded. Index may diverge until "
                "reindex.",
                document_id,
                exc_info=True,
            )

    async def mirror_delete(self, document_id: str) -> None:
        """Remove a deleted document from the sidecar."""
        if not self._config.enabled or self._client is None:
            return
        try:
            await self._client.delete(document_id)
        except Exception:
            logger.warning(
                "Hindsight mirror delete failed for document %s; the "
                "authoritative delete succeeded. Index may diverge until "
                "reindex.",
                document_id,
                exc_info=True,
            )
