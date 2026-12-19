"""Local multilingual embeddings (CPU, about 220 MB, no API)."""
import os
from functools import lru_cache
from pathlib import Path
MODEL = os.getenv("EMBEDDING_MODEL") or "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CACHE = os.getenv("MODEL_DIR") or str(Path(__file__).resolve().parents[2] / ".models")

@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding
    return TextEmbedding(MODEL, cache_dir=CACHE)

def embed(texts):
    return [v.tolist() for v in _model().embed(list(texts))]

@lru_cache(maxsize=2048)
def embed_one(text):
    return embed([text])[0]
