"""Unit tests for the Hindsight client wrapper (src/hindsight/client.py).

The wrapper is the single integration seam: All Hindsight API calls go
through it. Tests use a fake in place of the real `Hindsight` client so they
need no live sidecar and no network. They assert:
- construction reads only config and does no network I/O / discovery
- ensure_bank configures the bank with retain_extraction_mode="chunks"
- retain / recall / delete forward to the underlying client with the
  configured bank_id and the passed document_id
"""

from __future__ import annotations

import pytest

from bibliophage_server.config import HindsightConfig
from bibliophage_server.hindsight.client import HindsightClientWrapper


class _FakeChunkData:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeRecallResult:
    def __init__(self, document_id: str, text: str, chunk_id: str) -> None:
        self.document_id = document_id
        self.text = text
        self.chunk_id = chunk_id


class _FakeRecallResponse:
    def __init__(self, results, chunks) -> None:
        self.results = results
        self.chunks = chunks


class FakeHindsight:
    """Records calls; makes no network I/O."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.created_banks: list[dict] = []

    async def acreate_bank(self, bank_id, **kwargs):
        self.created_banks.append({"bank_id": bank_id, **kwargs})
        return {"bank_id": bank_id}

    async def aretain(self, bank_id, content, *, document_id=None, **kwargs):
        self.calls.append(
            (
                "aretain",
                bank_id,
                content,
                document_id,
                kwargs.get("strategy"),
            ),
        )
        return {"document_id": document_id}

    async def arecall(self, bank_id, query, *, include_chunks=False, **kwargs):
        self.calls.append(("arecall", bank_id, query, include_chunks))
        self.last_recall_kwargs = kwargs
        return _FakeRecallResponse(
            results=[_FakeRecallResult("doc-1", "chunk text", "chunk-1")],
            chunks={"chunk-1": _FakeChunkData("chunk text")},
        )

    async def adelete_documents(self, bank_id, *, document_ids=None, **kwargs):
        self.calls.append(("adelete_documents", bank_id, document_ids))
        return {"deleted": document_ids}


@pytest.fixture
def cfg() -> HindsightConfig:
    return HindsightConfig(
        enabled=True,
        host="127.0.0.1",
        port=8888,
        bank_id="bibliophage",
    )


@pytest.mark.unit
def test_construction_does_no_network_io(cfg) -> None:
    # Constructing the wrapper with the real client factory must not touch the
    # network: we pass a sentinel factory and assert it is only *called*, with
    # the base_url assembled from config, never a discovery round-trip.
    created = {}

    def factory(base_url):
        created["base_url"] = base_url
        return FakeHindsight()

    wrapper = HindsightClientWrapper(cfg, client_factory=factory)
    assert created["base_url"] == "http://127.0.0.1:8888"
    # No calls were issued during construction.
    assert wrapper._client.calls == []


@pytest.mark.unit
async def test_ensure_bank_configures_retain_strategies(cfg) -> None:
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    await wrapper.ensure_bank()
    assert len(fake.created_banks) == 1
    created = fake.created_banks[0]
    assert created["bank_id"] == "bibliophage"
    # Each strategy carries BOTH its extraction mode and its observation
    # behavior — selecting a strategy by name at retain time selects both.
    strategies = created["retain_strategies"]
    assert strategies["canon"]["retain_extraction_mode"] == "verbatim"
    assert strategies["canon"]["enable_observations"] is False
    assert strategies["notes"]["retain_extraction_mode"] == "concise"
    assert strategies["notes"]["enable_observations"] is True


@pytest.mark.unit
async def test_retain_forwards_strategy_name(cfg) -> None:
    # Observation behavior rides on the named strategy's bank config, so retain
    # only needs to pass the strategy name (not a per-call observation flag —
    # the client's aretain has no such parameter).
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    await wrapper.retain("doc-42", "the document body", strategy="canon")
    assert fake.calls == [
        ("aretain", "bibliophage", "the document body", "doc-42", "canon"),
    ]


@pytest.mark.unit
async def test_recall_requests_chunks_and_uses_bank(cfg) -> None:
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    resp = await wrapper.recall("a query", include_chunks=True)
    assert fake.calls == [("arecall", "bibliophage", "a query", True)]
    assert resp.results[0].document_id == "doc-1"


@pytest.mark.unit
async def test_delete_forwards_document_id_list(cfg) -> None:
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    await wrapper.delete("doc-7")
    assert fake.calls == [("adelete_documents", "bibliophage", ["doc-7"])]


# ---- task 10.1: retain a chat conversation turn (no python-server doc) -----


@pytest.mark.unit
async def test_retain_chat_turn_forwards_chat_strategy(cfg) -> None:
    # A chat turn is retained like any content, under the configured chat
    # strategy, keyed by a chat-memory id that is NOT a python-server document
    # id. The wrapper still forwards bank_id, content, id and strategy.
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    await wrapper.retain(
        "chat:abc123",
        "user: what is a grapple?\nassistant: ...",
        strategy="chat",
    )
    assert fake.calls == [
        (
            "aretain",
            "bibliophage",
            "user: what is a grapple?\nassistant: ...",
            "chat:abc123",
            "chat",
        ),
    ]


@pytest.mark.unit
async def test_retain_chat_turn_synthesizes_chat_id_and_uses_chat_strategy(
    cfg,
) -> None:
    # retain_chat_turn keys the memory by a synthesized chat:<uuid> id (no
    # python-server document owns it) and retains under the configured chat
    # strategy. It returns the synthesized id.
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    returned = await wrapper.retain_chat_turn("user: hi\nassistant: hello")
    assert returned.startswith("chat:")
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call[0] == "aretain"
    assert call[1] == "bibliophage"
    assert call[2] == "user: hi\nassistant: hello"
    assert call[3] == returned  # keyed by the synthesized id
    assert call[4] == "chat"  # the configured chat strategy


# ---- tune-hindsight-recall: recall forwards configured params to arecall ----


def _cfg_with_recall(**recall_kwargs):
    from bibliophage_server.config import (
        HindsightRecallConfig,
    )

    return HindsightConfig(
        enabled=True,
        bank_id="bibliophage",
        recall=HindsightRecallConfig(**recall_kwargs),
    )


@pytest.mark.unit
async def test_recall_forwards_set_params_and_omits_unset() -> None:
    from bibliophage_server.config import HindsightMinScores, HindsightRerank

    cfg = _cfg_with_recall(
        max_tokens=2048,
        budget="low",
        min_scores=HindsightMinScores(final=0.4),  # reranker/semantic/keyword unset
        rerank=HindsightRerank(prune=True),  # dedup unset
        # max_chunk_tokens, types, prefer_observations left unset
    )
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    await wrapper.recall("a query", include_chunks=True)

    kw = fake.last_recall_kwargs
    # Set scalars forwarded.
    assert kw["max_tokens"] == 2048
    assert kw["budget"] == "low"
    # Unset scalars omitted entirely (Hindsight's own default applies).
    assert "max_chunk_tokens" not in kw
    assert "types" not in kw
    assert "prefer_observations" not in kw
    # min_scores forwarded as a dict of only the set stages.
    assert kw["min_scores"] == {"final": 0.4}
    # rerank forwarded as a dict of only the set flags.
    assert kw["rerank"] == {"prune": True}


@pytest.mark.unit
async def test_recall_omits_empty_min_scores_and_rerank() -> None:
    from bibliophage_server.config import HindsightMinScores, HindsightRerank

    # All-None min_scores / rerank must not be forwarded at all.
    cfg = _cfg_with_recall(
        min_scores=HindsightMinScores(),
        rerank=HindsightRerank(),
    )
    fake = FakeHindsight()
    wrapper = HindsightClientWrapper(cfg, client_factory=lambda _u: fake)
    await wrapper.recall("q", include_chunks=True)
    kw = fake.last_recall_kwargs
    assert "min_scores" not in kw
    assert "rerank" not in kw
