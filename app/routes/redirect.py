from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.middleware.rate_limiter import RateLimiter, get_client_ip
from app.services.analytics import record_click
from app.services.url_service import URLExpiredError, URLNotFoundError, resolve_short_url

router = APIRouter(tags=["Redirect"])

_settings = get_settings()
redirect_rate_limit = RateLimiter(
    bucket="redirect",
    max_requests=_settings.rate_limit_redirect_requests,
    window_seconds=_settings.rate_limit_redirect_window,
)


@router.get("/{short_code}", dependencies=[Depends(redirect_rate_limit)])
async def redirect_to_original(
    short_code: str,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Resolve a short code (Redis cache-aside -> PostgreSQL) and redirect."""
    settings = get_settings()
    redis_client = getattr(request.app.state, "redis", None)

    try:
        original_url, cache_hit = await resolve_short_url(db, redis_client, short_code, settings)
    except URLNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Short URL not found",
        ) from exc
    except URLExpiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Short URL has expired or been deactivated",
        ) from exc

    session_factory = request.app.state.session_factory
    background_tasks.add_task(
        record_click,
        session_factory,
        short_code,
        get_client_ip(request),
        request.headers.get("user-agent"),
        request.headers.get("referer"),
    )

    redirect_headers = dict(response.headers)
    redirect_headers["Cache-Control"] = "no-store"
    redirect_headers["X-Cache"] = "HIT" if cache_hit else "MISS"

    return RedirectResponse(
        url=original_url,
        status_code=status.HTTP_302_FOUND,
        headers=redirect_headers,
    )
