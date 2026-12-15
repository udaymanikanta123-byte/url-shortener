import logging
from datetime import timedelta

from sqlalchemy import desc, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import ClickEvent, URLRecord, ensure_utc, utc_now
from app.schemas import (
    AnalyticsResponse,
    DailyClickCount,
    RecentClick,
    ReferrerStat,
)
from app.services.url_service import URLNotFoundError, is_record_expired

logger = logging.getLogger(__name__)


async def record_click(
    session_factory: async_sessionmaker[AsyncSession],
    short_code: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
    referer: str | None = None,
) -> None:
    """Record a redirect click asynchronously in a dedicated DB session."""
    try:
        async with session_factory() as db:
            await db.execute(
                update(URLRecord)
                .where(URLRecord.short_code == short_code)
                .values(click_count=URLRecord.click_count + 1)
            )
            db.add(
                ClickEvent(
                    short_code=short_code,
                    clicked_at=utc_now(),
                    ip_address=ip_address[:64] if ip_address else None,
                    user_agent=user_agent[:512] if user_agent else None,
                    referer=referer[:512] if referer else None,
                )
            )
            await db.commit()
    except Exception as exc:
        logger.warning("Failed to record click analytics for %s: %s", short_code, exc)


async def get_analytics(db: AsyncSession, short_code: str) -> AnalyticsResponse:
    """Aggregate click statistics for a short URL."""
    record_res = await db.execute(select(URLRecord).where(URLRecord.short_code == short_code))
    record = record_res.scalar_one_or_none()
    if record is None:
        raise URLNotFoundError(short_code)

    now = utc_now()
    cutoff_24h = now - timedelta(hours=24)
    cutoff_7d = now - timedelta(days=7)
    cutoff_14d = now - timedelta(days=14)

    clicks_24h = (
        await db.execute(
            select(func.count(ClickEvent.id)).where(
                ClickEvent.short_code == short_code,
                ClickEvent.clicked_at >= cutoff_24h,
            )
        )
    ).scalar_one()

    clicks_7d = (
        await db.execute(
            select(func.count(ClickEvent.id)).where(
                ClickEvent.short_code == short_code,
                ClickEvent.clicked_at >= cutoff_7d,
            )
        )
    ).scalar_one()

    daily_rows = (
        await db.execute(
            select(
                func.date(ClickEvent.clicked_at).label("day"),
                func.count(ClickEvent.id).label("cnt"),
            )
            .where(
                ClickEvent.short_code == short_code,
                ClickEvent.clicked_at >= cutoff_14d,
            )
            .group_by(func.date(ClickEvent.clicked_at))
            .order_by(func.date(ClickEvent.clicked_at))
        )
    ).all()

    daily_clicks = [
        DailyClickCount(date=str(row.day), clicks=int(row.cnt))
        for row in daily_rows
    ]

    ref_expr = func.coalesce(ClickEvent.referer, "Direct")
    referrer_rows = (
        await db.execute(
            select(
                ref_expr.label("ref"),
                func.count(ClickEvent.id).label("cnt"),
            )
            .where(ClickEvent.short_code == short_code)
            .group_by(ref_expr)
            .order_by(desc("cnt"))
            .limit(5)
        )
    ).all()

    top_referrers = [
        ReferrerStat(referer=str(row.ref), clicks=int(row.cnt))
        for row in referrer_rows
    ]

    recent_rows = (
        await db.execute(
            select(ClickEvent)
            .where(ClickEvent.short_code == short_code)
            .order_by(desc(ClickEvent.clicked_at), desc(ClickEvent.id))
            .limit(10)
        )
    ).scalars().all()

    recent_clicks = [
        RecentClick(
            clicked_at=ensure_utc(ev.clicked_at),
            ip_address=ev.ip_address,
            user_agent=ev.user_agent,
            referer=ev.referer,
        )
        for ev in recent_rows
    ]

    return AnalyticsResponse(
        short_code=record.short_code,
        original_url=record.original_url,
        total_clicks=record.click_count,
        clicks_last_24h=int(clicks_24h),
        clicks_last_7d=int(clicks_7d),
        is_active=record.is_active,
        is_expired=is_record_expired(record),
        created_at=ensure_utc(record.created_at),
        expires_at=ensure_utc(record.expires_at),
        daily_clicks=daily_clicks,
        top_referrers=top_referrers,
        recent_clicks=recent_clicks,
    )
