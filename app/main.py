from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Response, status
from fastapi.responses import HTMLResponse

from app.config import get_settings
from app.database import AsyncSessionLocal, check_db_health, engine, init_db
from app.redis_client import check_redis_health, create_redis_client
from app.routes import redirect as redirect_routes
from app.routes import urls as url_routes
from app.schemas import HealthResponse
from app.services.id_generator import DistributedIDGenerator

TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "index.html"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database schema/indexes, Redis pool, and distributed ID generator."""
    settings = get_settings()
    await init_db(engine)

    redis_client = create_redis_client(settings.redis_url)
    id_generator = DistributedIDGenerator(
        redis_client=redis_client,
        block_size=settings.id_block_size,
        start_offset=settings.id_start_offset,
    )

    async with AsyncSessionLocal() as session:
        await id_generator.seed_from_db(session)

    app.state.redis = redis_client
    app.state.id_generator = id_generator
    app.state.session_factory = AsyncSessionLocal
    app.state.db_engine = engine

    try:
        yield
    finally:
        await redis_client.aclose()
        await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        description="Distributed URL shortener built with FastAPI, PostgreSQL, Redis, and Docker.",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def home() -> HTMLResponse:
        return HTMLResponse(TEMPLATE_PATH.read_text(encoding="utf-8"))

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    async def health(response: Response) -> HealthResponse:
        db_ok = await check_db_health(getattr(app.state, "db_engine", engine))
        redis_ok = await check_redis_health(getattr(app.state, "redis", None))
        overall_ok = db_ok and redis_ok
        if not db_ok:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(
            status="healthy" if overall_ok else "degraded",
            postgres="ok" if db_ok else "unavailable",
            redis="ok" if redis_ok else "unavailable",
        )

    app.include_router(url_routes.router)
    app.include_router(redirect_routes.router)
    return app


app = create_app()
