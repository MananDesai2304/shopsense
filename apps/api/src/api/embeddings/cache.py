"""VectorCache (spec 006): vectors in SQLite keyed by (model, dims, key, text_sha256), so a
new model, size or text is a miss. Each put_many is one commit. Close it when done."""

import sqlite3
from collections.abc import Iterable
from pathlib import Path

import numpy as np

SCHEMA = """CREATE TABLE IF NOT EXISTS vectors (
    model TEXT NOT NULL, dims INTEGER NOT NULL, key TEXT NOT NULL, text_sha256 TEXT NOT NULL,
    vector BLOB NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (model, dims, key, text_sha256))"""


class VectorCache:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        with self._conn:
            self._conn.execute(SCHEMA)

    def get(self, model: str, dims: int, key: str, sha: str) -> np.ndarray | None:
        row = self._conn.execute(
            "SELECT vector FROM vectors"
            " WHERE model = ? AND dims = ? AND key = ? AND text_sha256 = ?",
            (model, dims, key, sha),
        ).fetchone()
        return None if row is None else np.frombuffer(row[0], dtype=np.float32).copy()

    def put_many(
        self, model: str, dims: int, rows: Iterable[tuple[str, str, np.ndarray]]
    ) -> None:
        """Store (key, sha, vector) rows as float32 in one transaction."""
        with self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO vectors (model, dims, key, text_sha256, vector)"
                " VALUES (?, ?, ?, ?, ?)",
                [
                    (model, dims, k, s, np.asarray(v, np.float32).tobytes())
                    for k, s, v in rows
                ],
            )

    def close(self) -> None:
        self._conn.close()
