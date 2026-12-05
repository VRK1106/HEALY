"""Embeddings from local Ollama, with a hashed bag-of-words fallback when it is not there."""
import hashlib
import math
import re

DIM = 256


def hashed(text: str) -> list[float]:
    vector = [0.0] * DIM
    for word in re.findall(r"[a-z_]{3,}", text.lower()):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIM] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def embed(text: str, router) -> list[float]:
    client = router.providers.get("ollama") if router else None
    model = router.settings.embed_model if router else ""
    if client and model in client.models():
        try:
            return client.embed(model, text)
        except Exception:
            pass
    return hashed(text)
