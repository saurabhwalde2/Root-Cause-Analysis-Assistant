"""The embedding port and its local FastEmbed adapter (ONNX on CPU; nothing leaves the machine).

bge models are trained with an instruction prefix for queries, so queries and documents are
embedded through different methods (`query_embed` vs `passage_embed`).
"""

from typing import Protocol

import numpy as np

from rca.config import Settings


class Embedder(Protocol):
    """The embedding port: separate methods for documents and queries."""

    model_name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Normalised vectors for documents (passages)."""

    def embed_query(self, text: str) -> list[float]:
        """A normalised vector for a search query."""


class FastEmbedder:
    """FastEmbed `TextEmbedding` with an explicit cache directory (no env-var reliance)."""

    def __init__(self, model_name: str, dim: int, cache_dir: str, batch_size: int = 32) -> None:
        """Load the ONNX model from `cache_dir` (baked into the image)."""
        from fastembed import TextEmbedding  # heavy import; only when actually used

        self.model_name = model_name
        self.dim = dim
        self._batch = batch_size
        self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Normalised passage embeddings, in batches."""
        vectors = self._model.passage_embed(texts, batch_size=self._batch)
        return [_normalise(vector) for vector in vectors]

    def embed_query(self, text: str) -> list[float]:
        """A normalised query embedding (with bge's query instruction)."""
        return _normalise(next(iter(self._model.query_embed([text]))))

    def warm_up(self) -> None:
        """Load the model and run one embedding so the first real query is fast."""
        self.embed_query("warm up")


def make_embedder(settings: Settings) -> FastEmbedder:
    """Build the configured embedder; fails fast if its dimension disagrees with the column."""
    embedder = FastEmbedder(settings.embed_model, settings.embed_dim, settings.embed_cache_dir)
    if len(embedder.embed_query("dimension check")) != settings.embed_dim:
        raise ValueError(f"{settings.embed_model} does not produce {settings.embed_dim}-d vectors")
    return embedder


def to_vector_literal(values: list[float]) -> str:
    """pgvector's text form, e.g. "[0.1234567,-0.0456789]", for a `%s::vector` parameter."""
    return "[" + ",".join(f"{value:.7f}" for value in values) + "]"


def _normalise(vector: np.ndarray) -> list[float]:
    """The vector scaled to unit length, as plain floats."""
    norm = float(np.linalg.norm(vector)) or 1.0
    return [float(value) / norm for value in vector]
