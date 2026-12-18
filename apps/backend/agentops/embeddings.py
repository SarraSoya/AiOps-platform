from __future__ import annotations

import hashlib
import math
import os
import re
import threading
from functools import lru_cache


MODEL_ID = os.getenv(
    "EMBEDDING_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
DIMENSIONS = 384
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.:/-]*", re.IGNORECASE)
_model = None
_model_lock = threading.Lock()


def _legacy_hash_embed(text: str, dimensions: int = DIMENSIONS) -> list[float]:
    """Test-only compatibility path for environments without FastEmbed."""

    vector = [0.0] * dimensions
    tokens = TOKEN_RE.findall(text.lower())
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * (1.0 + math.log1p(len(token)))
    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        vector = [value / norm for value in vector]
    return vector


def _semantic_model():
    global _model
    if os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true":
        return None
    with _model_lock:
        if _model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as error:
                if (
                    os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true"
                    or os.getenv("EMBEDDING_ALLOW_HASH_FALLBACK", "false").lower() == "true"
                ):
                    return None
                raise RuntimeError(
                    "FastEmbed is required; hash embeddings are disabled in production"
                ) from error
            _model = TextEmbedding(model_name=MODEL_ID, threads=1)
    return _model


@lru_cache(maxsize=2048)
def _embed_cached(text: str, purpose: str) -> tuple[float, ...]:
    model = _semantic_model()
    if model is None:
        return tuple(_legacy_hash_embed(text))
    if purpose == "query" and hasattr(model, "query_embed"):
        values = next(iter(model.query_embed([text])))
    elif purpose == "passage" and hasattr(model, "passage_embed"):
        values = next(iter(model.passage_embed([text])))
    else:
        values = next(iter(model.embed([text])))
    vector = [float(value) for value in values]
    if len(vector) != DIMENSIONS:
        raise RuntimeError(
            f"embedding model {MODEL_ID} returned {len(vector)} dimensions; expected {DIMENSIONS}"
        )
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        raise RuntimeError(f"embedding model {MODEL_ID} returned a zero vector")
    vector = [value / norm for value in vector]
    return tuple(vector)


def embed(text: str, dimensions: int = DIMENSIONS, *, purpose: str = "passage") -> list[float]:
    """Return a versioned local semantic embedding for a query or passage."""

    if dimensions != DIMENSIONS:
        raise ValueError(f"embedding dimensions must equal {DIMENSIONS}")
    if purpose not in {"query", "passage"}:
        raise ValueError("embedding purpose must be query or passage")
    return list(_embed_cached(text, purpose))


def as_pgvector(values: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in values) + "]"

