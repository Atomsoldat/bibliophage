"""Unit tests for chat conversation-memory retention (tasks §10).

After a chat turn streams to completion, the chat path retains the user
message + assistant reply as ONE memory (one-memory-per-turn) via the
Hindsight client's `retain_chat_turn`. The retain is degrade-safe: a failure
is logged and swallowed so the chat response still completes, and it is a
no-op when the sidecar is disabled.

The service is constructed via `__new__` (bypassing DB/LLM wiring) and its
collaborators are faked, matching the style of test_hindsight_recall.py.
"""

from __future__ import annotations

import pytest

from bibliophage.v1alpha3 import chat_pb2 as api
from bibliophage_server.config import HindsightConfig


class _FakeChatModel:
    """Streams a fixed set of token chunks."""

    def __init__(self, tokens) -> None:
        self._tokens = tokens

    async def astream(self, _messages):
        for tok in self._tokens:
            yield _Chunk(tok)


class _Chunk:
    def __init__(self, content) -> None:
        self.content = content


class _FakeLLM:
    def __init__(self, tokens) -> None:
        self.chat_model = _FakeChatModel(tokens)


class _FakeChatClient:
    """Records retain_chat_turn calls; can be made to raise."""

    def __init__(self, raises=False) -> None:
        self.retained: list[str] = []
        self._raises = raises

    async def retain_chat_turn(self, content: str) -> str:
        if self._raises:
            raise RuntimeError("sidecar unreachable")
        self.retained.append(content)
        return "chat:fake-id"


def _make_service(cfg, chat_client, tokens):
    """Build a ChatServiceImplementation without touching DB/LLM/config."""
    from bibliophage_server.chat.service import ChatServiceImplementation

    svc = ChatServiceImplementation.__new__(ChatServiceImplementation)
    svc._hindsight_config = cfg
    svc._recall_adapter = None
    svc._chat_memory_client = chat_client
    svc.llm = _FakeLLM(tokens)

    # Neutralise collaborators the retain path does not need.
    async def _no_context(_ids):
        return []

    async def _no_chunks(query, top_k):
        return []

    svc._fetch_context_documents = _no_context
    svc._retrieve_chunks = _no_chunks

    def _build_messages(**_kwargs):
        return []

    svc._build_llm_messages = _build_messages

    def _build_metadata_chunk(_docs, _chunks, _dropped=None):
        return api.ChatResponseChunk(type=api.METADATA, content="")

    svc._build_metadata_chunk = _build_metadata_chunk
    return svc


async def _drain(svc, message):
    req = api.ChatRequest(message=message, enable_auto_retrieval=False)
    chunks = [chunk async for chunk in svc.stream_chat(req, None)]
    return chunks


@pytest.mark.unit
async def test_chat_retains_turn_after_completion() -> None:
    cfg = HindsightConfig(enabled=True)
    client = _FakeChatClient()
    svc = _make_service(cfg, client, tokens=["Hel", "lo!"])

    chunks = await _drain(svc, "what is a grapple?")

    # The stream still completes with a DONE chunk.
    assert any(c.type == api.DONE for c in chunks)
    # Exactly one memory retained, containing both the user message and the
    # assembled assistant reply.
    assert len(client.retained) == 1
    memory = client.retained[0]
    assert "what is a grapple?" in memory
    assert "Hello!" in memory


@pytest.mark.unit
async def test_chat_retain_failure_is_swallowed() -> None:
    cfg = HindsightConfig(enabled=True)
    client = _FakeChatClient(raises=True)
    svc = _make_service(cfg, client, tokens=["ok"])

    chunks = await _drain(svc, "hi")

    # Degrade-safe: the retain raised, but the response still completed with
    # DONE and no ERROR chunk.
    assert any(c.type == api.DONE for c in chunks)
    assert not any(c.type == api.ERROR for c in chunks)


@pytest.mark.unit
async def test_no_retain_when_sidecar_disabled() -> None:
    cfg = HindsightConfig(enabled=False)
    client = _FakeChatClient()
    svc = _make_service(cfg, client, tokens=["ok"])
    # Disabled: the chat-memory client is not even built in __init__; simulate
    # that by setting it None, and assert stream_chat makes no retain attempt.
    svc._chat_memory_client = None

    chunks = await _drain(svc, "hi")

    assert any(c.type == api.DONE for c in chunks)
    assert client.retained == []
