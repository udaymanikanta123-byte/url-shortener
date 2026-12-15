import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import URLRecord, ensure_utc, utc_now
from app.schemas import ShortenRequest
from app.services.id_generator import DistributedIDGenerator, encode_base62

logger = logging.getLogger(__name__)

NOT_FOUND_SENTINEL = "__NOT_FOUND__"


class URLNotFoundError(Exception):
    """Raised when a short code does not exist."""


class URLExpiredError(Exception):
    """Raised when a short URL has expired or been deactivated."""


class AliasConflictError(Exception):
    """Raised when a requested custom alias is already in use."""


def _cache_key(short_code: str) -> str:
    return f"url:{short_code}"


def compute_cache_ttl(expires_at: datetime | None, default_ttl: int) -> int:
    """Clamp cache TTL so cached entries expire no later than the URL itself."""
    if expires_at is None:
        return default_ttl
    remaining = int((ensure_utc(expires_at) - utc_now()).total_seconds())
    return max(1, min(default_ttl, remaining))


async def _write_cache(
    redis_client,
    short_code: str,
    original_url: str,
    expires_at: datetime | None,
    default_ttl: int,
) -> None:
    if redis_client is None:
        return
    try:
        ttl = compute_cache_ttl(expires_at, default_ttl)
        payload = json.dumps(
            {
                "original_url": original_url,
                "expires_at": ensure_utc(expires_at).isoformat() if expires_at else None,
            }
        )
        await redis_client.set(_cache_key(short_code), payload, ex=ttl)
    except Exception as exc:
        logger.warning("Redis cache write failed for %s: %s", short_code, exc)


async def _write_negative_cache(redis_client, short_code: str, ttl: int) -> None:
    if redis_client is None:
        return
    try:
        await redis_client.set(_cache_key(short_code), NOT_FOUND_SENTINEL, ex=max(1, ttl))
    except Exception as exc:
        logger.warning("Redis negative cache write failed for %s: %s", short_code, exc)


async def invalidate_cache(redis_client, short_code: str) -> None:
    if redis_client is None:
        return
    try:
        await redis_client.delete(_cache_key(short_code))
    except Exception as exc:
        logger.warning("Redis cache invalidation failed for %s: %s", short_code, exc)


def is_record_expired(record: URLRecord) -> bool:
    if not record.is_active:
        return True
    if record.expires_at is None:
        return False
    return ensure_utc(record.expires_at) <= utc_now()


async def create_short_url(
    db: AsyncSession,
    redis_client,
    id_generator: DistributedIDGenerator,
    payload: ShortenRequest,
    settings: Settings,
) -> URLRecord:
    """Create and persist a shortened URL, warming the Redis cache."""
    now = utc_now()
    expires_at: datetime | None = payload.expires_at
    if payload.expires_in_seconds is not None:
        expires_at = now + timedelta(seconds=payload.expires_in_seconds)

    original_url = str(payload.url)

    if payload.custom_alias:
        existing = await db.execute(
            select(URLRecord.id).where(URLRecord.short_code == payload.custom_alias)
        )
        if existing.scalar_one_or_none() is not None:
            raise AliasConflictError(f"Custom alias '{payload.custom_alias}' is already in use")

        new_id = await id_generator.next_id(db)
        record = URLRecord(
            id=new_id,
            short_code=payload.custom_alias,
            original_url=original_url,
            is_custom_alias=True,
            created_at=now,
            expires_at=expires_at,
        )
        db.add(record)
        try:
            await db.commit()
            await db.refresh(record)
        except IntegrityError as exc:
            await db.rollback()
            raise AliasConflictError(
                f"Custom alias '{payload.custom_alias}' is already in use"
            ) from exc

        await _write_cache(
            redis_client,
            record.short_code,
            record.original_url,
            record.expires_at,
            settings.cache_ttl_seconds,
        )
        return record

    # Auto-generated distributed Base62 short code; retry only if an earlier custom alias took it.
    for _ in range(5):
        new_id = await id_generator.next_id(db)
        short_code = encode_base62(new_id)
        record = URLRecord(
            id=new_id,
            short_code=short_code,
            original_url=original_url,
            is_custom_alias=False,
            created_at=now,
            expires_at=expires_at,
        )
        db.add(record)
        try:
            await db.commit()
            await db.refresh(record)
            await _write_cache(
                redis_client,
                record.short_code,
                record.original_url,
                record.expires_at,
                settings.cache_ttl_seconds,
            )
            return record
        except IntegrityError:
            await db.rollback()
            continue

    raise RuntimeError("Failed to allocate a unique short code after multiple attempts")


async def resolve_short_url(
    db: AsyncSession,
    redis_client,
    short_code: str,
    settings: Settings,
) -> tuple[str, bool]:
    """
    Resolve a short code to its destination URL.

    Returns (original_url, cache_hit).
    Raises URLNotFoundError or URLExpiredError when unavailable.
    """
    if redis_client is not None:
        try:
            cached = await redis_client.get(_cache_key(short_code))
            if cached is not None:
                if cached == NOT_FOUND_SENTINEL:
                    raise URLNotFoundError(short_code)
                data = json.loads(cached)
                raw_exp = data.get("expires_at")
                if raw_exp:
                    exp_dt = datetime.fromisoformat(raw_exp)
                    if ensure_utc(exp_dt) <= utc_now():
                        await invalidate_cache(redis_client, short_code)
                        raise URLExpiredError(short_code)
                return data["original_url"], True
        except (URLNotFoundError, URLExpiredError):
            raise
        except Exception as exc:
            logger.warning("Redis cache read failed for %s: %s", short_code, exc)

    result = await db.execute(select(URLRecord).where(URLRecord.short_code == short_code))
    record = result.scalar_one_or_none()

    if record is None:
        await _write_negative_cache(redis_client, short_code, settings.negative_cache_ttl_seconds)
        raise URLNotFoundError(short_code)

    if is_record_expired(record):
        await invalidate_cache(redis_client, short_code)
        raise URLExpiredError(short_code)

    await _write_cache(
        redis_client,
        record.short_code,
        record.original_url,
        record.expires_at,
        settings.cache_ttl_seconds,
    )
    return record.original_url, False


async def get_url_record(db: AsyncSession, short_code: str) -> URLRecord:
    """Fetch full URL metadata or raise URLNotFoundError."""
    result = await db.execute(select(URLRecord).where(URLRecord.short_code == short_code))
    record = result.scalar_one_or_none()
    if record is None:
        raise URLNotFoundError(short_code)
    return record


async def deactivate_url(db: AsyncSession, redis_client, short_code: str) -> None:
    """Deactivate a short URL and evict it from Redis."""
    result = await db.execute(
        update(URLRecord)
        .where(URLRecord.short_code == short_code, URLRecord.is_active.is_(True))
        .values(is_active=False)
    )
    if result.rowcount == 0:
        existing = await db.execute(select(URLRecord.id).where(URLRecord.short_code == short_code))
        if existing.scalar_one_or_none() is None:
            raise URLNotFoundError(short_code)
    await db.commit()
    await invalidate_cache(redis_client, short_code)
