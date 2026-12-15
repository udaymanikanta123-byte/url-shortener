from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def create_engine_and_sessionmaker(
    database_url: str | None = None,
    pool_size: int | None = None,
    max_overflow: int | None = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Build an async SQLAlchemy engine and session factory."""
    settings = get_settings()
    url = database_url or settings.database_url

    engine_kwargs: dict = {
        "echo": settings.debug,
        "future": True,
        "pool_pre_ping": True,
    }
    if not url.startswith("sqlite"):
        engine_kwargs["pool_size"] = pool_size or settings.db_pool_size
        engine_kwargs["max_overflow"] = max_overflow or settings.db_max_overflow

    engine = create_async_engine(url, **engine_kwargs)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return engine, session_factory


engine, AsyncSessionLocal = create_engine_and_sessionmaker()


async def init_db(target_engine: AsyncEngine | None = None) -> None:
    """Create tables and indexes if they do not already exist."""
    db_engine = target_engine or engine
    # Import models so metadata is populated before create_all.
    import app.models  # noqa: F401

    async with db_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "postgresql":
            settings = get_settings()
            await conn.execute(
                text(
                    f"CREATE SEQUENCE IF NOT EXISTS url_id_seq "
                    f"START WITH {int(settings.id_start_offset)} INCREMENT BY 1"
                )
            )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    async with AsyncSessionLocal() as session:
        yield session


async def check_db_health(target_engine: AsyncEngine | None = None) -> bool:
    """Verify PostgreSQL/database connectivity."""
    db_engine = target_engine or engine
    try:
        async with db_engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
