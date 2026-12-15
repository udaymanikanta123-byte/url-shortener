from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# Use BIGINT on PostgreSQL for billions of rows, and INTEGER on SQLite so PK autoincrement works in tests.
PKBigInt = BigInteger().with_variant(Integer, "sqlite")


def utc_now() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize a datetime to timezone-aware UTC (handles SQLite naive roundtrips)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class URLRecord(Base):
    """Shortened URL mapping and aggregate metadata."""

    __tablename__ = "urls"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    short_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    original_url: Mapped[str] = mapped_column(Text, nullable=False)
    is_custom_alias: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    click_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        # O(log N) lookup on redirect & uniqueness guarantee across replicas.
        Index("ix_urls_short_code", "short_code", unique=True),
        # Partial index keeps expiration scans fast while ignoring permanent URLs.
        Index(
            "ix_urls_expires_at",
            "expires_at",
            postgresql_where=text("expires_at IS NOT NULL"),
        ),
        # Fast sorting/listing of recently created URLs.
        Index("ix_urls_created_at", "created_at"),
    )


class ClickEvent(Base):
    """Individual redirect event used for click analytics."""

    __tablename__ = "click_events"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    short_code: Mapped[str] = mapped_column(String(32), nullable=False)
    clicked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    referer: Mapped[str | None] = mapped_column(String(512), nullable=True)

    __table_args__ = (
        # Composite index supports fast per-URL time-range analytics over millions of clicks.
        Index("ix_click_events_short_code_clicked_at", "short_code", "clicked_at"),
    )
