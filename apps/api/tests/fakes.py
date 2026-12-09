"""Test doubles shared across test modules (spec 006)."""

import hashlib
import re

from api.embeddings.embed import DIMS


class FakeEmbedder:
    """Bag-of-words hash into DIMS: shared words, close vectors. Raw counts, calls recorded."""

    model, dims = "fake-bow", DIMS

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [self.vector(t) for t in texts]

    @staticmethod
    def vector(text: str) -> list[float]:
        v = [0.0] * DIMS
        for word in re.findall(r"[a-z0-9]+", text.lower()):  # md5: hash() is salted
            v[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIMS] += 1.0
        return v
