import asyncio
import logging

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
BASE = len(BASE62_ALPHABET)
CHAR_TO_INDEX = {ch: idx for idx, ch in enumerate(BASE62_ALPHABET)}


def encode_base62(num: int) -> str:
    """Encode a non-negative integer into a Base62 string."""
    if num < 0:
        raise ValueError("num must be non-negative")
    if num == 0:
        return BASE62_ALPHABET[0]
    digits: list[str] = []
    while num > 0:
        num, rem = divmod(num, BASE)
        digits.append(BASE62_ALPHABET[rem])
    return "".join(reversed(digits))


def decode_base62(code: str) -> int:
    """Decode a Base62 string back into its integer ID."""
    if not code:
        raise ValueError("code cannot be empty")
    num = 0
    for ch in code:
        if ch not in CHAR_TO_INDEX:
            raise ValueError(f"Invalid Base62 character: {ch!r}")
        num = num * BASE + CHAR_TO_INDEX[ch]
    return num


class DistributedIDGenerator:
    """
    Collision-free distributed ID generator.

    Each API instance leases a contiguous block of IDs (e.g. 1000) from Redis via
    atomic INCRBY, serving steady-state IDs from memory with zero DB round-trips.
    If Redis is unavailable, it falls back to a PostgreSQL sequence (or MAX(id)+1).
    """

    REDIS_COUNTER_KEY = "shortener:id_counter"

    def __init__(self, redis_client, block_size: int = 1000, start_offset: int = 100_000_000):
        self.redis = redis_client
        self.block_size = max(1, block_size)
        self.start_offset = start_offset
        self._lock = asyncio.Lock()
        self._current_id = 0
        self._max_id = -1

    async def seed_from_db(self, db: AsyncSession) -> None:
        """Ensure the Redis ID counter is at least MAX(urls.id) + 1."""
        from app.models import URLRecord

        if self.redis is None:
            return
        try:
            result = await db.execute(select(func.max(URLRecord.id)))
            db_max = result.scalar_one_or_none() or 0
            floor_value = max(self.start_offset, db_max + 1)

            current_raw = await self.redis.get(self.REDIS_COUNTER_KEY)
            if current_raw is None:
                # SET NX avoids overwriting a higher value raced by another replica.
                await self.redis.set(self.REDIS_COUNTER_KEY, floor_value, nx=True)
            else:
                current_val = int(current_raw)
                if current_val < floor_value:
                    await self.redis.incrby(self.REDIS_COUNTER_KEY, floor_value - current_val)
        except Exception as exc:
            logger.warning("Failed to seed distributed ID counter from DB: %s", exc)

    async def next_id(self, db: AsyncSession) -> int:
        """Allocate the next globally unique integer ID."""
        async with self._lock:
            if self._current_id <= self._max_id:
                allocated = self._current_id
                self._current_id += 1
                return allocated

            # Lease a fresh block from Redis if available.
            if self.redis is not None:
                try:
                    # Initialize lazily if key vanished (e.g., Redis restart without persistence).
                    await self.redis.set(self.REDIS_COUNTER_KEY, self.start_offset, nx=True)
                    block_end = await self.redis.incrby(self.REDIS_COUNTER_KEY, self.block_size)
                    block_start = block_end - self.block_size + 1
                    self._current_id = block_start + 1
                    self._max_id = block_end
                    return block_start
                except Exception as exc:
                    logger.warning("Redis ID block allocation failed, falling back to DB: %s", exc)

            # Fallback: PostgreSQL sequence or MAX(id)+1 on SQLite.
            return await self._fallback_db_id(db)

    async def _fallback_db_id(self, db: AsyncSession) -> int:
        from app.models import URLRecord

        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            seq_val = (await db.execute(text("SELECT nextval('url_id_seq')"))).scalar_one()
            max_val = (await db.execute(select(func.max(URLRecord.id)))).scalar_one_or_none() or 0
            return max(int(seq_val), int(max_val) + 1)

        max_val = (await db.execute(select(func.max(URLRecord.id)))).scalar_one_or_none()
        return max(self.start_offset, (int(max_val) + 1) if max_val is not None else self.start_offset)
