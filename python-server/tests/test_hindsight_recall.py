"""Unit tests for the Hindsight recall adapter + chat source selection.

The adapter queries the sidecar recall, maps hits back to python-server
documents by document_id, and DROPS hits whose document no longer exists.
Chat picks its retrieval source from config: Hindsight recall when
`chat_retrieval` is on, else the existing pgvector search_similar; and it
falls back to search_similar if the sidecar is unreachable.
"""

from __future__ import annotations

import pytest

from bibliophage_server.config import HindsightConfig
from bibliophage_server.hindsight.recall import HindsightRecallAdapter, RecallHit


class _FakeChunkData:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeResult:
    def __init__(self, document_id, text, chunk_id) -> None:
        self.document_id = document_id
        self.text = text
        self.chunk_id = chunk_id
        self.scores = None


class _FakeResponse:
    def __init__(self, results, chunks) -> None:
        self.results = results
        self.chunks = chunks


class FakeWrapper:
    def __init__(self, response, raises=False) -> None:
        self._response = response
        self._raises = raises
        self.recall_calls: list = []

    async def recall(self, query, *, include_chunks=True):
        self.recall_calls.append((query, include_chunks))
        if self._raises:
            raise RuntimeError("sidecar unreachable")
        return self._response


class FakeDb:
    def __init__(self, existing_ids) -> None:
        self._existing = set(existing_ids)

    async def get_document_by_id(self, document_id):
        if document_id in self._existing:
            return {"document_id": document_id, "title": f"Doc {document_id}"}
        return None


@pytest.mark.unit
async def test_recall_maps_hits_to_document_ids() -> None:
    resp = _FakeResponse(
        results=[_FakeResult("doc-1", "verbatim chunk", "chunk-1")],
        chunks={"chunk-1": _FakeChunkData("verbatim chunk")},
    )
    wrapper = FakeWrapper(resp)
    adapter = HindsightRecallAdapter(wrapper, FakeDb(existing_ids={"doc-1"}))
    hits = await adapter.recall("the query")
    assert wrapper.recall_calls == [("the query", True)]
    assert hits == [
        RecallHit(
            document_id="doc-1",
            chunk_text="verbatim chunk",
            chunk_id="chunk-1",
            document_name="Doc doc-1",
        )
    ]


@pytest.mark.unit
async def test_recall_drops_hits_for_missing_documents() -> None:
    resp = _FakeResponse(
        results=[
            _FakeResult("doc-gone", "orphan chunk", "chunk-9"),
            _FakeResult("doc-ok", "kept chunk", "chunk-2"),
        ],
        chunks={
            "chunk-9": _FakeChunkData("orphan chunk"),
            "chunk-2": _FakeChunkData("kept chunk"),
        },
    )
    adapter = HindsightRecallAdapter(FakeWrapper(resp), FakeDb(existing_ids={"doc-ok"}))
    hits = await adapter.recall("q")
    assert [h.document_id for h in hits] == ["doc-ok"]


# ---- chat source selection ------------------------------------------------


@pytest.mark.unit
async def test_chat_uses_search_similar_when_chat_retrieval_off(monkeypatch) -> None:
    from bibliophage_server.chat.service import ChatServiceImplementation

    cfg = HindsightConfig(enabled=True, chat_retrieval=False)
    svc = ChatServiceImplementation.__new__(ChatServiceImplementation)
    svc._hindsight_config = cfg
    svc._recall_adapter = None  # off -> never consulted

    called = {"search_similar": False}

    async def fake_fetch(query, top_k):
        called["search_similar"] = True
        return []

    svc._fetch_retrieved_chunks = fake_fetch
    out = await svc._retrieve_chunks(query="q", top_k=5)
    assert called["search_similar"] is True
    assert out == []


@pytest.mark.unit
async def test_chat_uses_recall_when_chat_retrieval_on() -> None:
    from bibliophage_server.chat.service import (
        ChatServiceImplementation,
        RetrievedChunkInfo,
    )

    cfg = HindsightConfig(enabled=True, chat_retrieval=True)
    resp = _FakeResponse(
        results=[_FakeResult("doc-1", "chunk text", "chunk-1")],
        chunks={"chunk-1": _FakeChunkData("chunk text")},
    )
    adapter = HindsightRecallAdapter(FakeWrapper(resp), FakeDb(existing_ids={"doc-1"}))

    svc = ChatServiceImplementation.__new__(ChatServiceImplementation)
    svc._hindsight_config = cfg
    svc._recall_adapter = adapter

    async def fail_fetch(query, top_k):
        raise AssertionError("search_similar should not be called when recall is on")

    svc._fetch_retrieved_chunks = fail_fetch
    out = await svc._retrieve_chunks(query="q", top_k=5)
    assert len(out) == 1
    assert isinstance(out[0], RetrievedChunkInfo)
    assert out[0].document_id == "doc-1"
    assert out[0].content == "chunk text"


@pytest.mark.unit
async def test_chat_falls_back_to_search_similar_when_sidecar_unreachable() -> None:
    from bibliophage_server.chat.service import ChatServiceImplementation

    cfg = HindsightConfig(enabled=True, chat_retrieval=True)
    adapter = HindsightRecallAdapter(
        FakeWrapper(None, raises=True),
        FakeDb(existing_ids=set()),
    )

    svc = ChatServiceImplementation.__new__(ChatServiceImplementation)
    svc._hindsight_config = cfg
    svc._recall_adapter = adapter

    called = {"search_similar": False}

    async def fake_fetch(query, top_k):
        called["search_similar"] = True
        return []

    svc._fetch_retrieved_chunks = fake_fetch
    out = await svc._retrieve_chunks(query="q", top_k=5)
    assert called["search_similar"] is True
    assert out == []
