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
    assert list(hits) == [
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


# ---- task 10.7: chat-memory hits survive the orphan-drop ------------------


@pytest.mark.unit
async def test_recall_keeps_chat_memory_hits() -> None:
    # A chat-memory hit (id shaped `chat:*`) is NOT owned by a python-server
    # document, so get_document_by_id would return None. It must be KEPT, not
    # dropped as an orphan, so conversation memory is returned alongside docs.
    resp = _FakeResponse(
        results=[
            _FakeResult("chat:abc", "we agreed the boss is a lich", "chunk-c"),
            _FakeResult("doc-ok", "rules text", "chunk-2"),
        ],
        chunks={
            "chunk-c": _FakeChunkData("we agreed the boss is a lich"),
            "chunk-2": _FakeChunkData("rules text"),
        },
    )
    # The DB knows only doc-ok; it does NOT know chat:abc.
    adapter = HindsightRecallAdapter(FakeWrapper(resp), FakeDb(existing_ids={"doc-ok"}))
    hits = await adapter.recall("q")
    ids = {h.document_id for h in hits}
    assert ids == {"chat:abc", "doc-ok"}
    chat_hit = next(h for h in hits if h.document_id == "chat:abc")
    assert chat_hit.chunk_text == "we agreed the boss is a lich"


@pytest.mark.unit
async def test_recall_still_drops_deleted_document_hits_with_chat_present() -> None:
    # A deleted-document orphan (non-chat id, absent from the DB) is still
    # dropped even when chat memories are in the same result set.
    resp = _FakeResponse(
        results=[
            _FakeResult("chat:xyz", "chat memory", "chunk-c"),
            _FakeResult("doc-gone", "stale doc chunk", "chunk-9"),
        ],
        chunks={
            "chunk-c": _FakeChunkData("chat memory"),
            "chunk-9": _FakeChunkData("stale doc chunk"),
        },
    )
    adapter = HindsightRecallAdapter(FakeWrapper(resp), FakeDb(existing_ids=set()))
    hits = await adapter.recall("q")
    assert [h.document_id for h in hits] == ["chat:xyz"]


@pytest.mark.unit
async def test_recall_keeps_derived_memory_with_no_document_id() -> None:
    # Hindsight's extracted facts / observations / world memories are derived
    # from ingested text and legitimately have document_id = None (they are not
    # owned by any single document). These MUST be kept — they are the memory
    # layer. Dropping them on a falsy document_id was the bug that made the
    # agent unable to recall conversation facts even though retain worked.
    resp = _FakeResponse(
        results=[
            _FakeResult(None, "User is Zarbustibal; assistant is Lysander", "chunk-w"),
            _FakeResult("doc-ok", "rules text", "chunk-2"),
        ],
        chunks={
            "chunk-w": _FakeChunkData("User is Zarbustibal; assistant is Lysander"),
            "chunk-2": _FakeChunkData("rules text"),
        },
    )
    adapter = HindsightRecallAdapter(FakeWrapper(resp), FakeDb(existing_ids={"doc-ok"}))
    hits = await adapter.recall("who am I")
    texts = {h.chunk_text for h in hits}
    assert "User is Zarbustibal; assistant is Lysander" in texts
    assert "rules text" in texts


# ---- tune-hindsight-recall: max_hits cap + drop accounting ----------------


@pytest.mark.unit
async def test_recall_result_is_iterable_as_hits() -> None:
    # Backward-friendly: the recall result yields hits when iterated, so
    # existing `for hit in await recall(...)` callers keep working.
    resp = _FakeResponse(
        results=[_FakeResult("doc-1", "c", "chunk-1")],
        chunks={"chunk-1": _FakeChunkData("c")},
    )
    adapter = HindsightRecallAdapter(FakeWrapper(resp), FakeDb(existing_ids={"doc-1"}))
    out = await adapter.recall("q")
    hits = list(out)
    assert [h.document_id for h in hits] == ["doc-1"]
    # And exposes drop accounting.
    assert hasattr(out, "drops")


@pytest.mark.unit
async def test_recall_caps_kept_hits_at_max_hits_and_counts_overflow() -> None:
    # With max_hits=2, keep the first 2 mapped hits; the rest are dropped and
    # counted under the over-cap reason.
    results = [_FakeResult(f"doc-{i}", f"c{i}", f"chunk-{i}") for i in range(5)]
    chunks = {f"chunk-{i}": _FakeChunkData(f"c{i}") for i in range(5)}
    resp = _FakeResponse(results=results, chunks=chunks)
    existing = {f"doc-{i}" for i in range(5)}
    adapter = HindsightRecallAdapter(
        FakeWrapper(resp),
        FakeDb(existing_ids=existing),
        max_hits=2,
    )
    out = await adapter.recall("q")
    hits = list(out)
    assert len(hits) == 2
    assert out.drops["over_max_hits"] == 3


@pytest.mark.unit
async def test_recall_counts_missing_document_drops() -> None:
    resp = _FakeResponse(
        results=[
            _FakeResult("doc-gone", "orphan", "chunk-9"),
            _FakeResult("doc-ok", "kept", "chunk-2"),
        ],
        chunks={"chunk-9": _FakeChunkData("orphan"), "chunk-2": _FakeChunkData("kept")},
    )
    adapter = HindsightRecallAdapter(FakeWrapper(resp), FakeDb(existing_ids={"doc-ok"}))
    out = await adapter.recall("q")
    assert [h.document_id for h in out] == ["doc-ok"]
    assert out.drops["missing_document"] == 1


@pytest.mark.unit
async def test_recall_no_cap_when_max_hits_unset() -> None:
    results = [_FakeResult(f"doc-{i}", f"c{i}", f"chunk-{i}") for i in range(5)]
    chunks = {f"chunk-{i}": _FakeChunkData(f"c{i}") for i in range(5)}
    resp = _FakeResponse(results=results, chunks=chunks)
    adapter = HindsightRecallAdapter(
        FakeWrapper(resp),
        FakeDb(existing_ids={f"doc-{i}" for i in range(5)}),
        max_hits=None,
    )
    out = await adapter.recall("q")
    assert len(list(out)) == 5
    assert out.drops.get("over_max_hits", 0) == 0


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
