import logging
import math

from fastapi import HTTPException, Request, Response, status

from app.config import get_settings

logger = logging.getLogger(__name__)

# Atomic fixed-window counter: increments key and initializes expiry on first request.
RATE_LIMIT_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("PEXPIRE", KEYS[1], ARGV[1])
end
local pttl = redis.call("PTTL", KEYS[1])
return {current, pttl}
"""


def get_client_ip(request: Request) -> str:
    """Extract client IP, honoring reverse-proxy forwarding headers."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Reusable Redis-backed per-IP rate limiter dependency."""

    def __init__(self, bucket: str, max_requests: int, window_seconds: int):
        self.bucket = bucket
        self.max_requests = max_requests
        self.window_seconds = window_seconds

    async def __call__(self, request: Request, response: Response) -> None:
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return

        redis_client = getattr(request.app.state, "redis", None)
        if redis_client is None:
            return

        client_ip = get_client_ip(request)
        key = f"rl:{self.bucket}:{client_ip}"
        window_ms = self.window_seconds * 1000

        try:
            result = await redis_client.eval(RATE_LIMIT_LUA, 1, key, window_ms)
            current_count = int(result[0])
            pttl_ms = max(0, int(result[1]))
        except Exception as exc:
            # Fail open if Redis is temporarily unavailable so traffic isn't dropped.
            logger.warning("Rate limiter Redis check failed (%s): %s", self.bucket, exc)
            return

        reset_seconds = max(1, math.ceil(pttl_ms / 1000)) if pttl_ms else self.window_seconds
        remaining = max(0, self.max_requests - current_count)

        headers = {
            "X-RateLimit-Limit": str(self.max_requests),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset_seconds),
        }

        if current_count > self.max_requests:
            headers["Retry-After"] = str(reset_seconds)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded. Try again in {reset_seconds} seconds.",
                headers=headers,
            )

        for header_name, header_val in headers.items():
            response.headers[header_name] = header_val
