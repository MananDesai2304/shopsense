"""Spec 006b, criteria 27-28. No network: the guard blocks genai.Client; a stub client is injected."""

import threading
from collections import Counter
from types import SimpleNamespace

import pytest
from google.genai import errors, types

from api.embeddings.embed import DIMS
from api.embeddings.vertex import VertexEmbedder


def test_no_google_guard() -> None:  # 27
    with pytest.raises(RuntimeError, match="must not call the Google API"):
        VertexEmbedder()


class StubModels:
    """Answers "c" before "a", and fails "b" once with a 429. Vectors are [ord(text)] * DIMS."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.finished: list[str] = []
        self.c_done = threading.Event()
        self.failed_b = False
        self.lock = threading.Lock()

    def embed_content(self, **kwargs):
        text = kwargs["contents"].parts[0].text
        with self.lock:
            self.requests.append(kwargs)
            if text == "b" and not self.failed_b:
                self.failed_b = True
                raise errors.ClientError(
                    429,
                    {
                        "error": {
                            "code": 429,
                            "message": "quota",
                            "status": "RESOURCE_EXHAUSTED",
                        }
                    },
                )
        if text == "a":
            assert self.c_done.wait(timeout=5), "c never finished"
        with self.lock:
            self.finished.append(text)
        if text == "c":
            self.c_done.set()
        return SimpleNamespace(
            embeddings=[SimpleNamespace(values=[float(ord(text))] * DIMS)]
        )


def test_vertex_request_shape() -> None:  # 28
    models, sleeps = StubModels(), []
    embedder = VertexEmbedder(SimpleNamespace(models=models), sleep=sleeps.append)

    vectors = embedder.embed(["a", "b", "c"])

    assert [v[0] for v in vectors] == [ord("a"), ord("b"), ord("c")]
    assert all(len(v) == DIMS for v in vectors)
    assert models.finished.index("c") < models.finished.index(
        "a"
    )  # answered out of order
    sent = [r["contents"].parts[0].text for r in models.requests]
    assert Counter(sent) == {
        "a": 1,
        "b": 2,
        "c": 1,
    }  # only the 429'd call was sent again
    assert len(sleeps) == 1
    for r in models.requests:
        assert r["model"] == "gemini-embedding-2"
        assert (
            isinstance(r["contents"], types.Content)
            and len(r["contents"].parts or []) == 1
        )
        assert r["config"].output_dimensionality == 1536
        assert r["config"].task_type is None


def test_vertex_gives_up_after_five_attempts() -> None:
    class AlwaysBusy:
        calls = 0

        def embed_content(self, **_kwargs):
            AlwaysBusy.calls += 1
            raise errors.ServerError(503, {"error": {"code": 503, "message": "busy"}})

    sleeps: list[float] = []
    embedder = VertexEmbedder(SimpleNamespace(models=AlwaysBusy()), sleep=sleeps.append)
    with pytest.raises(RuntimeError, match="failed 5 times"):
        embedder.embed(["a"])
    assert AlwaysBusy.calls == 5
    assert sleeps == [1.0, 2.0, 4.0, 8.0]
