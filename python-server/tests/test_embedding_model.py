"""Unit tests for embeddings/model.py cache_folder wiring + dim assertion.

Network-free: HuggingFaceEmbeddings is monkeypatched so no model downloads.
Covers:
- task 4.1: the loader is constructed with cache_folder=<configured cache_dir>
"""

from __future__ import annotations

import pytest

from embeddings import model as model_mod


@pytest.fixture(autouse=True)
def _reset_singleton():
    model_mod._embeddings_model = None
    yield
    model_mod._embeddings_model = None


@pytest.mark.unit
def test_loader_uses_configured_cache_folder(monkeypatch) -> None:
    captured = {}

    class _FakeEmbeddings:
        def __init__(self, *, model_name, model_kwargs, encode_kwargs, cache_folder) -> None:
            captured["model_name"] = model_name
            captured["cache_folder"] = cache_folder

    monkeypatch.setattr(model_mod, "HuggingFaceEmbeddings", _FakeEmbeddings)
    # Force CPU so device resolution needs no GPU.
    monkeypatch.setattr(model_mod.torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(model_mod.torch.xpu, "is_available", lambda: False)
    monkeypatch.setattr(model_mod.torch.backends.mps, "is_available", lambda: False)

    configured_cache = "../tauri/sidecars/cache"

    class _EmbCfg:
        model_name = "BAAI/bge-large-en-v1.5"
        embedding_device = "cpu"
        cache_dir = configured_cache

    class _Settings:
        embedding = _EmbCfg()

    monkeypatch.setattr(model_mod, "get_settings", lambda: _Settings())

    model_mod.get_embeddings_model()

    assert captured["cache_folder"] == configured_cache