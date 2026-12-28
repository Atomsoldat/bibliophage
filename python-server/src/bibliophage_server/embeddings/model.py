"""Embedding model client.

Embeddings are produced by llama-server's OpenAI-compatible /v1/embeddings
endpoint (the same server that serves chat, in router mode), not by an
in-process model. The served model id comes from config — the user declares
which model is correct in bibliophage.toml; we use that id directly. This
mirrors chat/llm_access.py and keeps PyTorch out of the embedding path.
"""

from __future__ import annotations

import logging

from langchain_openai import OpenAIEmbeddings

from bibliophage_server.config import get_settings

logger = logging.getLogger(__name__)

_embedding_model: OpenAIEmbeddings | None = None

# llama-server ignores the key unless started with --api-key, but the OpenAI
# SDK requires a non-empty value. Same dummy key as chat/llm_access.py.
_DUMMY_API_KEY = "sk-no-key-required"


def get_embedding_model() -> OpenAIEmbeddings:
    """Get the embedding client singleton.

    Points at llama-server's /v1 base URL (shared with the chat client) and
    requests the configured embedding model id. Construction does no network
    I/O; the first embed call is what actually hits the server.
    """
    global _embedding_model  # noqa: PLW0603
    if _embedding_model is None:
        settings = get_settings()
        model_name = settings.embedding.model_name
        base_url = settings.inference.base_url
        logger.info(
            "Initialising embedding client: %s with model %s",
            base_url,
            model_name,
        )
        _embedding_model = OpenAIEmbeddings(
            base_url=base_url,
            api_key=_DUMMY_API_KEY,
            model=model_name,
            check_embedding_ctx_length=False,
        )
        logger.info("Embedding client ready: %s", model_name)
    return _embedding_model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Generate embedding vectors for a batch of texts.

    Returns one vector per input text, in the same order.
    """
    if not texts:
        return []
    model = get_embedding_model()
    logger.info("Generating embeddings for %d texts", len(texts))
    return model.embed_documents(texts)


def embed_query(text: str) -> list[float]:
    """Generate an embedding vector for a single search query."""
    model = get_embedding_model()
    return model.embed_query(text)
