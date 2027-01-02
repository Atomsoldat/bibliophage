"""Thin wrapper around the Hindsight HTTP client — the single integration seam.

Construction reads only config and builds no network connection (the
underlying `hindsight_client.Hindsight` only assembles an HTTP config in its
constructor, consistent with the no-runtime-discovery stance). The sidecar is
first contacted on the first real `ensure_bank`/`retain`/`recall`/`delete`.

All five methods forward to the async Hindsight client with the configured
`bank_id`, so callers never pass it. `chunks` extraction mode means retain
stores verbatim chunk text with no LLM extraction.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from bibliophage_server.config import HindsightConfig

logger = logging.getLogger(__name__)


def _default_client_factory(base_url: str) -> Any:
    """Build the real Hindsight client. Imported lazily so the dependency is
    only required when the sidecar is actually used."""
    from hindsight_client import Hindsight

    return Hindsight(base_url)


class HindsightClientWrapper:
    """Config-addressed wrapper over the async Hindsight client."""

    def __init__(
        self,
        config: HindsightConfig,
        client_factory: Callable[[str], Any] = _default_client_factory,
    ) -> None:
        self._config = config
        # Addressed by config alone — no discovery, no model probe.
        base_url = f"http://{config.host}:{config.port}"
        self._client = client_factory(base_url)

    @property
    def bank_id(self) -> str:
        return self._config.bank_id

    async def ensure_bank(self) -> None:
        """Create/configure the bank with the configured retain strategies.

        Each strategy carries a ``retain_extraction_mode`` and an
        ``enable_observations`` flag, so selecting a strategy by name at retain
        time selects both the extraction mode and whether Hindsight's
        observation/consolidation layer runs over that document. (The client's
        ``aretain`` has no per-call observation toggle — it rides the strategy's
        bank config, resolved by Hindsight's engine.)
        """
        retain_strategies = {
            name: {
                "retain_extraction_mode": strat.extraction_mode,
                "enable_observations": strat.enable_observations,
            }
            for name, strat in self._config.strategies.items()
        }
        await self._client.acreate_bank(
            self._config.bank_id,
            retain_strategies=retain_strategies,
            retain_default_strategy=self._config.default_strategy,
        )

    async def retain(
        self,
        document_id: str,
        content: str,
        *,
        strategy: str | None = None,
    ) -> None:
        """Mirror a python-server document into the sidecar under its id.

        ``strategy`` selects the named retain strategy (extraction mode +
        observation behavior) configured on the bank; None lets Hindsight use
        the bank's default strategy.
        """
        await self._client.aretain(
            self._config.bank_id,
            content,
            document_id=document_id,
            strategy=strategy,
        )

    async def retain_chat_turn(self, content: str) -> str:
        """Retain one chat conversation turn as memory.

        Unlike a document mirror, a chat turn is NOT owned by a python-server
        document: it is keyed by a synthesized ``chat:<uuid>`` id (the proto's
        ChatRequest carries no conversation id, so turns are append-only) and
        retained under the configured chat strategy (observations on). Returns
        the synthesized id.

        TODO(review): per-turn uuid keying is append-only — revisit keying by a
        real conversation id (so a turn can update/replace an earlier one) once
        the chat proto carries a conversation/session id.
        """
        chat_id = f"chat:{uuid4()}"
        await self._client.aretain(
            self._config.bank_id,
            content,
            document_id=chat_id,
            strategy=self._config.chat_strategy,
        )
        return chat_id

    async def recall(self, query: str, *, include_chunks: bool = True) -> Any:
        """Query recall, returning the raw RecallResponse.

        Forwards the configured ``[hindsight.recall]`` pass-through parameters
        to ``arecall``, including only those the user set so unset ones use
        Hindsight's own defaults. The caller (recall adapter) maps each result
        back to the owning python-server document by `result.document_id`.
        """
        kwargs = self._recall_kwargs()
        return await self._client.arecall(
            self._config.bank_id,
            query,
            include_chunks=include_chunks,
            **kwargs,
        )

    def _recall_kwargs(self) -> dict[str, Any]:
        """Build the arecall keyword args from config, omitting unset fields.

        A None scalar is omitted entirely; ``min_scores`` / ``rerank`` are
        forwarded as dicts of only their set sub-fields, and omitted if empty.
        """
        r = self._config.recall
        kwargs: dict[str, Any] = {}
        for name in ("max_tokens", "budget", "max_chunk_tokens", "types", "prefer_observations"):
            value = getattr(r, name)
            if value is not None:
                kwargs[name] = value
        min_scores = {
            stage: score
            for stage in ("semantic", "keyword", "reranker", "final")
            if (score := getattr(r.min_scores, stage)) is not None
        }
        if min_scores:
            kwargs["min_scores"] = min_scores
        rerank = {
            flag: value
            for flag in ("prune", "dedup")
            if (value := getattr(r.rerank, flag)) is not None
        }
        if rerank:
            kwargs["rerank"] = rerank
        return kwargs

    async def delete(self, document_id: str) -> None:
        """Remove a document from the sidecar."""
        await self._client.adelete_documents(
            self._config.bank_id,
            document_ids=[document_id],
        )
