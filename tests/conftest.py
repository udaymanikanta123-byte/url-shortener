from collections.abc import AsyncGenerator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.database import Base, get_db
from app.main import create_app
from app.redis_client import InMemoryRedis
from app.services.id_generator import DistributedIDGenerator


@pytest_asyncio.fixture
async def test_env() -> AsyncGenerator[dict, None]:
    get_settings.cache_clear()
    settings = get_settings()

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    import app.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    fake_redis = InMemoryRedis()
    id_gen = DistributedIDGenerator(
        redis_client=fake_redis,
        block_size=10,
        start_offset=settings.id_start_offset,
    )

    app = create_app()
    app.state.redis = fake_redis
    app.state.id_generator = id_gen
    app.state.session_factory = session_factory
    app.state.db_engine = engine

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        yield {
            "client": client,
            "app": app,
            "redis": fake_redis,
            "session_factory": session_factory,
            "id_gen": id_gen,
        }

    app.dependency_overrides.clear()
    await engine.dispose()
