import time
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.database import Base, get_db
from app.main import create_app
from app.services.id_generator import DistributedIDGenerator


class FakeAsyncRedis:
    """In-memory async Redis stub supporting TTL, atomic counters, and Lua rate-limit eval."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}

    def _purge_if_expired(self, key: str) -> None:
        item = self._store.get(key)
        if item is not None:
            _, expires_at = item
            if expires_at is not None and time.monotonic() >= expires_at:
                del self._store[key]

    async def ping(self) -> bool:
        return True

    async def get(self, key: str) -> str | None:
        self._purge_if_expired(key)
        item = self._store.get(key)
        return item[0] if item is not None else None

    async def set(
        self,
        key: str,
        value: str | int,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool:
        self._purge_if_expired(key)
        if nx and key in self._store:
            return False
        expires_at = (time.monotonic() + ex) if ex is not None else None
        self._store[key] = (str(value), expires_at)
        return True

    async def incrby(self, key: str, amount: int) -> int:
        self._purge_if_expired(key)
        item = self._store.get(key)
        current = int(item[0]) if item is not None else 0
        expires_at = item[1] if item is not None else None
        new_val = current + amount
        self._store[key] = (str(new_val), expires_at)
        return new_val

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self._store:
                del self._store[key]
                removed += 1
        return removed

    async def eval(self, script: str, numkeys: int, *keys_and_args):
        key = str(keys_and_args[0])
        window_ms = int(keys_and_args[1])
        self._purge_if_expired(key)
        item = self._store.get(key)
        if item is None:
            new_val = 1
            expires_at = time.monotonic() + (window_ms / 1000.0)
            self._store[key] = (str(new_val), expires_at)
            return [new_val, window_ms]
        new_val = int(item[0]) + 1
        expires_at = item[1]
        self._store[key] = (str(new_val), expires_at)
        pttl_ms = max(0, int((expires_at - time.monotonic()) * 1000)) if expires_at else -1
        return [new_val, pttl_ms]

    async def aclose(self) -> None:
        return None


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

    fake_redis = FakeAsyncRedis()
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
