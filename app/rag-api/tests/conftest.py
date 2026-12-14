from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from app.config import Settings
from app.main import create_app


class FakeCache:
    """In-memory stand-in for Redis to exercise the hit/miss path deterministically."""

    def __init__(self) -> None:
        self.store: dict[str, dict[str, Any]] = {}

    @property
    def enabled(self) -> bool:
        return True

    async def get(self, key: str) -> tuple[str, dict[str, Any] | None]:
        if key in self.store:
            return "hit", dict(self.store[key])
        return "miss", None

    async def set(self, key: str, value: dict[str, Any]) -> None:
        self.store[key] = dict(value)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


def metric(name: str, labels: dict[str, str] | None = None) -> float:
    return REGISTRY.get_sample_value(name, labels or {}) or 0.0


@pytest.fixture
def settings() -> Settings:
    return Settings(redis_url="", gemini_api_key="")


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client
