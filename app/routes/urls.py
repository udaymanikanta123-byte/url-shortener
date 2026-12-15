from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.middleware.rate_limiter import RateLimiter
from app.models import ensure_utc
from app.schemas import (
    AnalyticsResponse,
    ShortenRequest,
    ShortenResponse,
    URLMetadataResponse,
)
from app.services.analytics import get_analytics
from app.services.url_service import (
    AliasConflictError,
    URLNotFoundError,
    create_short_url,
    deactivate_url,
    get_url_record,
    is_record_expired,
)

router = APIRouter(prefix="/api/v1", tags=["URLs & Analytics"])

_settings = get_settings()
shorten_rate_limit = RateLimiter(
    bucket="shorten",
    max_requests=_settings.rate_limit_shorten_requests,
    window_seconds=_settings.rate_limit_shorten_window,
)
analytics_rate_limit = RateLimiter(
    bucket="analytics",
    max_requests=_settings.rate_limit_analytics_requests,
    window_seconds=_settings.rate_limit_analytics_window,
)


def _build_short_url(request: Request, short_code: str) -> str:
    settings = get_settings()
    base = settings.base_url.rstrip("/") if settings.base_url else str(request.base_url).rstrip("/")
    return f"{base}/{short_code}"


@router.post(
    "/shorten",
    response_model=ShortenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(shorten_rate_limit)],
)
async def shorten_url(
    payload: ShortenRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ShortenResponse:
    """Generate a unique short URL (or register a custom alias)."""
    settings = get_settings()
    redis_client = getattr(request.app.state, "redis", None)
    id_generator = request.app.state.id_generator

    try:
        record = await create_short_url(db, redis_client, id_generator, payload, settings)
    except AliasConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return ShortenResponse(
        short_code=record.short_code,
        short_url=_build_short_url(request, record.short_code),
        original_url=record.original_url,
        is_custom_alias=record.is_custom_alias,
        created_at=ensure_utc(record.created_at),
        expires_at=ensure_utc(record.expires_at),
    )


@router.get("/urls/{short_code}", response_model=URLMetadataResponse)
async def get_url_metadata(
    short_code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> URLMetadataResponse:
    """Retrieve metadata for a short URL without incrementing click counters."""
    try:
        record = await get_url_record(db, short_code)
    except URLNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short URL not found") from exc

    return URLMetadataResponse(
        short_code=record.short_code,
        short_url=_build_short_url(request, record.short_code),
        original_url=record.original_url,
        is_custom_alias=record.is_custom_alias,
        click_count=record.click_count,
        is_active=record.is_active,
        is_expired=is_record_expired(record),
        created_at=ensure_utc(record.created_at),
        expires_at=ensure_utc(record.expires_at),
    )


@router.delete("/urls/{short_code}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_url(
    short_code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Deactivate a short URL and evict it from Redis cache."""
    redis_client = getattr(request.app.state, "redis", None)
    try:
        await deactivate_url(db, redis_client, short_code)
    except URLNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short URL not found") from exc


@router.get(
    "/analytics/{short_code}",
    response_model=AnalyticsResponse,
    dependencies=[Depends(analytics_rate_limit)],
)
async def url_analytics(
    short_code: str,
    db: AsyncSession = Depends(get_db),
) -> AnalyticsResponse:
    """Return click counts, daily breakdown, top referrers, and recent clicks."""
    try:
        return await get_analytics(db, short_code)
    except URLNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short URL not found") from exc
