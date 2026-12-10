"""VertexEmbedder (spec 006): gemini-embedding-2 on Vertex AI, the only code that talks to Google.

Vertex takes one Content per embed_content call for this model, so a chunk's texts go out as
separate calls from a thread pool. 429 and 5xx are retried per call with exponential backoff.
Auth is ADC; GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION pick the project and location.
"""

import os
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from google import genai
from google.genai import errors, types

from api.embeddings.embed import DIMS, EmbeddingError

MODEL = "gemini-embedding-2"
DEFAULT_LOCATION = "us"
WORKERS = 8
MAX_ATTEMPTS = 5


class VertexEmbedder:
    model, dims = MODEL, DIMS

    def __init__(
        self,
        client: Any = None,  # a genai.Client, or a stub with .models.embed_content in tests
        *,
        workers: int = WORKERS,
        max_attempts: int = MAX_ATTEMPTS,
        base_delay: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        # genai.Client is looked up at call time so the tests' no_google guard applies.
        self.client = client or genai.Client(
            vertexai=True,
            project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
            location=os.environ.get("GOOGLE_CLOUD_LOCATION") or DEFAULT_LOCATION,
        )
        self.workers, self.max_attempts = workers, max_attempts
        self.base_delay, self.sleep = base_delay, sleep
        # No task_type: gemini-embedding-2 rejects it; the text carries a prompt prefix instead.
        self.config = types.EmbedContentConfig(output_dimensionality=DIMS)

    def embed(self, texts: list[str]) -> Sequence[Sequence[float]]:
        """One vector per text, in input order (pool.map keeps order whatever finishes first)."""
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            return list(pool.map(self._embed_one, texts))

    def _embed_one(self, text: str) -> list[float]:
        content = types.Content(parts=[types.Part(text=text)])
        attempt = 1
        while True:
            try:
                result = self.client.models.embed_content(
                    model=self.model, contents=content, config=self.config
                )
            except errors.APIError as exc:
                if not _retryable(exc):
                    raise
                if attempt == self.max_attempts:
                    raise EmbeddingError(
                        f"embed_content failed {attempt} times, last: {exc.code} {exc.status}"
                    ) from exc
                self.sleep(self.base_delay * 2 ** (attempt - 1))
                attempt += 1
                continue
            embeddings = result.embeddings or []
            if len(embeddings) != 1 or embeddings[0].values is None:
                raise EmbeddingError(
                    f"expected 1 embedding for one text, got {len(embeddings)}"
                )
            return list(embeddings[0].values)


def _retryable(exc: errors.APIError) -> bool:
    return exc.code == 429 or (exc.code or 0) >= 500
