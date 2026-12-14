"""Redis response cache with graceful degradation.

Any Redis error results in outcome="bypass" and opens a short circuit breaker so a dead
Redis never adds connect-timeout latency to every request.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import time
from collections.abc import Sequence
from typing import Any, Protocol

import redis.asyncio as aioredis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

logger = logging.getLogger(__name__)


class CacheBackend(Protocol):
    async def get(self, key: str) -> tuple[str, dict[str, Any] | None]: ...
    async def set(self, key: str, value: dict[str, Any]) -> None: ...
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...

    @property
    def enabled(self) -> bool: ...


def cache_key(question: str, top_k: int, mode: str, history: Sequence[tuple[str, str]] = ()) -> str:
    """Key for a cached answer. A follow-up depends on the earlier turns, so they are part of it.

    The version prefix changes whenever the cached response schema does.
    """
    material = f"{' '.join(question.lower().split())}|{top_k}"
    if history:
        turns = [[role, " ".join(content.split())] for role, content in history]
        material += "|" + json.dumps(turns, ensure_ascii=False)
    digest = hashlib.sha256(material.encode()).hexdigest()[:32]
    return f"opspilot:v2:{mode}:{digest}"


class ResponseCache:
    def __init__(
        self,
        url: str,
        ttl_seconds: int = 300,
        timeout_seconds: float = 0.25,
        retry_after_seconds: float = 30.0,
    ) -> None:
        self._ttl = ttl_seconds
        self._retry_after = retry_after_seconds
        self._open_until = 0.0
        self._client: aioredis.Redis | None = None
        if url:
            self._client = aioredis.Redis.from_url(
                url,
                socket_timeout=timeout_seconds,
                socket_connect_timeout=timeout_seconds,
                retry=Retry(NoBackoff(), 0),
                decode_responses=True,
            )

    @property
    def enabled(self) -> bool:
        return self._client is not None

    def _available(self) -> bool:
        return self._client is not None and time.monotonic() >= self._open_until

    def _trip(self, exc: Exception) -> None:
        self._open_until = time.monotonic() + self._retry_after
        logger.warning(
            "Redis unavailable (%s); bypassing cache for %.0fs",
            exc.__class__.__name__,
            self._retry_after,
        )

    async def get(self, key: str) -> tuple[str, dict[str, Any] | None]:
        if not self._available():
            return "bypass", None
        try:
            raw = await self._client.get(key)  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001 - any Redis failure must degrade gracefully
            self._trip(exc)
            return "bypass", None
        if raw is None:
            return "miss", None
        try:
            return "hit", json.loads(raw)
        except ValueError:
            return "miss", None

    async def set(self, key: str, value: dict[str, Any]) -> None:
        if not self._available():
            return
        try:
            await self._client.set(key, json.dumps(value), ex=self._ttl)  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001
            self._trip(exc)

    async def ping(self) -> bool:
        """Live health check for the UI. While the breaker is open, report down without trying."""
        if not self._available():
            return False
        try:
            return bool(await self._client.ping())  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001
            self._trip(exc)
            return False

    async def close(self) -> None:
        if self._client is not None:
            with contextlib.suppress(Exception):
                await self._client.aclose()
