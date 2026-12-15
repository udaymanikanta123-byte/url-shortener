import logging
import time

import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger(__name__)


class InMemoryRedis:
    """In-memory async Redis replacement for tests and local dev (`REDIS_URL=memory://`)."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}

    def _purge_if_expired(self, key: str) -> None:
        item = self._store.get(key)
        if item is not None:
            _, expires_at = item
            if expires_at is not None and time.monotonic() >= expires_at:
                del self._store[key]

    async def ping(self) -> bool:
        return True

    async def get(self, key: str) -> str | None:
        self._purge_if_expired(key)
        item = self._store.get(key)
        return item[0] if item is not None else None

    async def set(
        self,
        key: str,
        value: str | int,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool:
        self._purge_if_expired(key)
        if nx and key in self._store:
            return False
        expires_at = (time.monotonic() + ex) if ex is not None else None
        self._store[key] = (str(value), expires_at)
        return True

    async def incrby(self, key: str, amount: int) -> int:
        self._purge_if_expired(key)
        item = self._store.get(key)
        current = int(item[0]) if item is not None else 0
        expires_at = item[1] if item is not None else None
        new_val = current + amount
        self._store[key] = (str(new_val), expires_at)
        return new_val

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self._store:
                del self._store[key]
                removed += 1
        return removed

    async def eval(self, script: str, numkeys: int, *keys_and_args):
        key = str(keys_and_args[0])
        window_ms = int(keys_and_args[1])
        self._purge_if_expired(key)
        item = self._store.get(key)
        if item is None:
            new_val = 1
            expires_at = time.monotonic() + (window_ms / 1000.0)
            self._store[key] = (str(new_val), expires_at)
            return [new_val, window_ms]
        new_val = int(item[0]) + 1
        expires_at = item[1]
        self._store[key] = (str(new_val), expires_at)
        pttl_ms = max(0, int((expires_at - time.monotonic()) * 1000)) if expires_at else -1
        return [new_val, pttl_ms]

    async def aclose(self) -> None:
        return None


def create_redis_client(redis_url: str | None = None) -> aioredis.Redis | InMemoryRedis:
    """Create an async Redis client, or an in-memory store when using `memory://`."""
    settings = get_settings()
    url = redis_url or settings.redis_url
    if url.startswith("memory://"):
        logger.info("Using in-memory Redis store (REDIS_URL=memory://)")
        return InMemoryRedis()
    return aioredis.from_url(
        url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
    )


async def check_redis_health(client: aioredis.Redis | InMemoryRedis | None) -> bool:
    """Return True if Redis responds to PING."""
    if client is None:
        return False
    try:
        return bool(await client.ping())
    except Exception as exc:
        logger.warning("Redis health check failed: %s", exc)
        return False
