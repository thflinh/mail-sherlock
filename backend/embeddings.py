import copy

import numpy as np

# BAAI/bge-base-en-v1.5 — retrieval-optimised, outperforms MiniLM on search benchmarks.
# Drop-in replacement; produces 768-dim normalised vectors.
EMBEDDING_DIM: int = 384
MODEL_NAME = "all-MiniLM-L6-v2"

_model = None
_counting_tokenizer = None


def _get_model():
    """Load SentenceTransformer on first use so OAuth/landing/health start without heavy imports."""
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME)
    return _model


def encode(texts: list[str]) -> np.ndarray:
    return _get_model().encode(
        texts, convert_to_numpy=True, normalize_embeddings=True
    )


def vectors_from_bytes(stored: list[bytes]) -> np.ndarray:
    """Vectors saved with .tobytes(), one per row. MongoDB reads bytes about ten times faster than lists."""
    return np.frombuffer(b"".join(stored), dtype=np.float32).reshape(-1, EMBEDDING_DIM)


def count_tokens(text: str) -> int:
    """Tokens the embedding model sees for `text`, not counting [CLS]/[SEP]."""
    global _counting_tokenizer
    if _counting_tokenizer is None:
        # A copy, because counting turns off the padding and truncation that encode() turns on. Sharing
        # one tokenizer made a search fail ("Already borrowed") while a sync was chunking emails.
        _counting_tokenizer = copy.deepcopy(_get_model().tokenizer)
    return len(_counting_tokenizer(text, add_special_tokens=False)["input_ids"])


def cosine_similarity(query_vec: np.ndarray, email_vecs: np.ndarray) -> np.ndarray:
    # Both are already L2-normalized, so dot product == cosine similarity
    return email_vecs @ query_vec


def warmup() -> None:
    """Load the model into memory now so the first search request is instant."""
    _get_model()
