"""Unit tests for embeddings.model.

Embeddings are produced by llama-server's /v1/embeddings endpoint via an
OpenAIEmbeddings client; there is no local model and no device resolution.
We stub the client so tests don't need a running server.
"""

import pytest

import bibliophage_server.embeddings.model as embeddings_module
from bibliophage_server.embeddings.model import embed_query, embed_texts


class _FakeClient:
    """Minimal stand-in for the OpenAIEmbeddings client."""

    def __init__(self):
        self.doc_calls: list[list[str]] = []
        self.query_calls: list[str] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.doc_calls.append(list(texts))
        return [[float(len(t)), float(i)] for i, t in enumerate(texts)]

    def embed_query(self, text: str) -> list[float]:
        self.query_calls.append(text)
        return [float(len(text))]


# ── embed_texts ─────────────────────────────────────────────────────────


@pytest.mark.unit
def test_embed_texts_delegates_to_singleton_client(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(embeddings_module, "get_embedding_model", lambda: fake)

    result = embed_texts(["alpha", "bravo", "ch"])

    assert fake.doc_calls == [["alpha", "bravo", "ch"]]
    assert result == [[5.0, 0.0], [5.0, 1.0], [2.0, 2.0]]


@pytest.mark.unit
def test_embed_texts_empty_input_short_circuits(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(embeddings_module, "get_embedding_model", lambda: fake)

    # Empty input must not hit the client at all.
    assert embed_texts([]) == []
    assert fake.doc_calls == []


@pytest.mark.unit
def test_embed_query_delegates_to_singleton_client(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(embeddings_module, "get_embedding_model", lambda: fake)

    assert embed_query("lichdom") == [7.0]
    assert fake.query_calls == ["lichdom"]


# ── get_embedding_model: configured id, no runtime discovery ──────────────


@pytest.mark.unit
def test_client_uses_configured_model_and_base_url(monkeypatch):
    """The client is built from config (base_url + model id), not discovery."""
    captured: dict[str, object] = {}

    class _FakeSettings:
        class inference:  # noqa: N801 - mimic nested settings attribute access
            base_url = "http://127.0.0.1:9931/v1"

        class embedding:  # noqa: N801
            model_name = "bge-large-en-v1.5-q8_0"

    def _fake_ctor(**kwargs):
        captured.update(kwargs)
        return _FakeClient()

    monkeypatch.setattr(embeddings_module, "get_settings", _FakeSettings)
    monkeypatch.setattr(embeddings_module, "OpenAIEmbeddings", _fake_ctor)
    # reset the singleton so the ctor actually runs
    monkeypatch.setattr(embeddings_module, "_embedding_model", None)

    embeddings_module.get_embedding_model()

    assert captured["base_url"] == "http://127.0.0.1:9931/v1"
    assert captured["model"] == "bge-large-en-v1.5-q8_0"
