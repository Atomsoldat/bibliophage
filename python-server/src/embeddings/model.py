"""Embedding model loader and device resolution.

Owns the HuggingFace embeddings singleton and the logic that picks an
inference device (cpu / cuda / xpu / mps) based on configuration and
available hardware.
"""

from __future__ import annotations

import logging
import re

import torch
from langchain_huggingface import HuggingFaceEmbeddings

from config import get_settings

logger = logging.getLogger(__name__)

_embedding_model: HuggingFaceEmbeddings | None = None


def _resolve_embedding_device(override: str) -> str:
    if re.fullmatch(r"cpu|cuda(:\d+)?|mps|xpu", override):
        logger.info(f"Embedding device selected via override: {override}")
        return override

    if override != "":
        errormsg = f"Unexpected value for embedding device: {override}"
        raise ValueError(errormsg)

    # cuda covers both NVIDIA and AMD (ROCm PyTorch exposes torch.cuda API)
    if torch.cuda.is_available():
        logger.info("Embedding device detected automatically: cuda")
        return "cuda"
    # Intel
    if torch.xpu.is_available():
        logger.info("Embedding device detected automatically: xpu")
        return "xpu"
    # this is apparently what the Macintosh people use
    if torch.backends.mps.is_available():
        logger.info("Embedding device detected automatically: mps")
        return "mps"
    logger.info("Embedding device auto detection failed, falling back to cpu")
    return "cpu"


def get_embedding_model() -> HuggingFaceEmbeddings:
    """Get the embedding model singleton."""
    global _embedding_model
    if _embedding_model is None:
        settings = get_settings()
        model_name = settings.embedding.model_name
        device = _resolve_embedding_device(settings.embedding.embedding_device)
        # TODO: unify the on-disk model-weights layout. This shares a parent
        # directory with the llama.cpp GGUF weights (flat .gguf files), but HF
        # uses its own nested `models--org--name/snapshots/...` layout inside
        # cache_folder.
        cache_folder = settings.embedding.cache_dir
        logger.info(
            "Loading embedding model: %s on device: %s (cache: %s)",
            model_name,
            device,
            cache_folder,
        )
        _embedding_model = HuggingFaceEmbeddings(
            model_name=model_name,
            model_kwargs={"device": device},
            encode_kwargs={"normalize_embeddings": True},
            cache_folder=cache_folder,
        )
        logger.info(f"Embeddings model loaded: {model_name}")
    return _embedding_model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Generate embedding vectors for a batch of texts.

    Returns one vector per input text, in the same order.
    """
    model = get_embedding_model()
    logger.info(f"Generating embeddings for {len(texts)} texts")
    return model.embed_documents(texts)


def embed_query(text: str) -> list[float]:
    """Generate an embedding vector for a single search query."""
    model = get_embedding_model()
    return model.embed_query(text)
