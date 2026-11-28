"""Local embeddings (nomic, 768-d) and chunking."""
import os
import threading
from functools import lru_cache

from fastembed import TextEmbedding

MODEL = "nomic-ai/nomic-embed-text-v1.5-Q"
MODEL_DIR = os.environ.get("MODEL_DIR", "/opt/models")
_lock = threading.Lock()


@lru_cache(maxsize=1)
def _model() -> TextEmbedding:
    return TextEmbedding(MODEL, cache_dir=MODEL_DIR, threads=4, local_files_only=True)


def _embed(text: str) -> list[float]:
    # One input per call: the quantized model's output depends on the batch (TRD section 5).
    with _lock:
        return next(iter(_model().embed([text]))).tolist()


def embed_doc(text: str) -> list[float]:
    return _embed("search_document: " + text[:2200])


def embed_query(text: str) -> list[float]:
    return _embed("search_query: " + text[:2200])


def chunks(text: str, size: int = 2000, overlap: int = 200) -> list[str]:
    """2,000-char pieces with ~50 tokens (200 chars) of overlap."""
    if len(text) <= size:
        return [text] if text.strip() else []
    return [text[i:i + size] for i in range(0, len(text) - overlap, size - overlap)]
