import logging

import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger(__name__)


def create_redis_client(redis_url: str | None = None) -> aioredis.Redis:
    """Create an async Redis client backed by a connection pool."""
    settings = get_settings()
    return aioredis.from_url(
        redis_url or settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
    )


async def check_redis_health(client: aioredis.Redis | None) -> bool:
    """Return True if Redis responds to PING."""
    if client is None:
        return False
    try:
        return bool(await client.ping())
    except Exception as exc:
        logger.warning("Redis health check failed: %s", exc)
        return False
