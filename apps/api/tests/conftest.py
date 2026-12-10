"""Shared fixtures.

- A guard (autouse) that keeps every test off the OpenAI API (spec 004).
- A guard (autouse) that keeps every test off Google's API (spec 006).
- A throwaway Postgres (testcontainers) with Alembic migrations. These need Docker. If Docker
  is not running, the tests that use them fail rather than skip.
"""

from collections.abc import Iterator
from pathlib import Path

import openai
import pytest
from alembic import command
from alembic.config import Config
from google import genai
from sqlalchemy import Engine, create_engine
from testcontainers.community.postgres import PostgresContainer

ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"
# Pinned: the floating pg16 tag moved to pgvector 1.0.0, which changed results under CI.
PGVECTOR_IMAGE = "pgvector/pgvector:0.8.7-pg16"


class RealClientBlocked(RuntimeError):
    """Raised when a test tries to build a real OpenAI or Google client."""


def _blocked_client(*_args, **_kwargs):
    raise RealClientBlocked(
        "tests must not call the OpenAI API; pass a FakeClient instead"
    )


@pytest.fixture(autouse=True)
def no_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches OpenAI: the key is removed and the client constructor raises."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(openai, "OpenAI", _blocked_client)


def _blocked_google_client(*_args, **_kwargs):
    raise RealClientBlocked(
        "tests must not call the Google API; inject a stub client instead"
    )


@pytest.fixture(autouse=True)
def no_google(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches Google: project settings are removed and genai.Client raises."""
    for var in (
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(genai, "Client", _blocked_google_client)


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    with PostgresContainer(PGVECTOR_IMAGE, driver="psycopg") as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
def engine(postgres_url: str) -> Iterator[Engine]:
    eng = create_engine(postgres_url)
    yield eng
    eng.dispose()


@pytest.fixture
def alembic_cfg(postgres_url: str) -> Config:
    cfg = Config(ALEMBIC_INI)
    # configparser treats % as interpolation, so escape it.
    cfg.set_main_option("sqlalchemy.url", postgres_url.replace("%", "%%"))
    return cfg


@pytest.fixture
def migrated_db(alembic_cfg: Config, engine: Engine) -> Iterator[Engine]:
    """An empty, fully migrated schema; torn back down to base after each test."""
    command.upgrade(alembic_cfg, "head")
    yield engine
    command.downgrade(alembic_cfg, "base")
