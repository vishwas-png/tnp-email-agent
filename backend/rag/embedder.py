"""Turns text into vectors with a small local model. No email text leaves this machine."""
import os
from functools import lru_cache
from pathlib import Path

MODEL_NAME = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384
# bge models are trained with this prefix on the question side only.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


@lru_cache(maxsize=1)
def get_model():
    # Imported and loaded on first use, so the API and tests start fast without it.
    from fastembed import TextEmbedding

    # FastEmbed's default cache is the temp folder, which Windows may clean up.
    cache_dir = os.getenv("EMBEDDING_CACHE_DIR") or str(Path.home() / ".cache" / "fastembed")
    return TextEmbedding(MODEL_NAME, cache_dir=cache_dir)


def embed_texts(texts: list[str]) -> list[list[float]]:
    return [vector.tolist() for vector in get_model().embed(texts, batch_size=16)]


def embed_query(question: str) -> list[float]:
    return embed_texts([QUERY_PREFIX + question])[0]
