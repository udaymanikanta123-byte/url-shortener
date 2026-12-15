# Shortly — Distributed URL Shortener

A clean, production-ready distributed URL shortener (similar to Bitly) built with **FastAPI**, **PostgreSQL**, **Redis**, and **Docker**.

## Architecture

```
                 ┌──────────────────────────┐
Client ─────────▶│  Nginx (optional LB)     │
                 └────────────┬─────────────┘
                              │
              ┌───────────────┴───────────────┐
              ▼                               ▼
     ┌─────────────────┐             ┌─────────────────┐
     │  FastAPI Node 1 │             │  FastAPI Node N │
     └────────┬────────┘             └────────┬────────┘
              │                               │
     ┌────────┴───────────────────────────────┴────────┐
     │                                                 │
     ▼                                                 ▼
┌─────────────────────────┐             ┌─────────────────────────┐
│         Redis           │             │       PostgreSQL        │
│ • Hot URL Cache-Aside   │             │ • urls (indexed)        │
│ • Negative Cache (404)  │             │ • click_events (indexed)│
│ • ID Block Allocator    │             │ • Sequence Fallback     │
│ • Lua Rate Limiter      │             │                         │
└─────────────────────────┘             └─────────────────────────┘
```

## Key Features

- **Collision-Free Distributed Short Codes**: Stateless API replicas lease contiguous blocks of IDs (e.g. `1000` at a time) from Redis via `INCRBY` and encode them with **Base62** (`0-9a-zA-Z`)—zero collision retries and zero DB round-trips per ID in steady state, with automatic PostgreSQL sequence fallback.
- **Custom Aliases & Reserved Path Guard**: Supports `custom_alias` (`3–32` chars) with `409 Conflict` handling and reserved keyword protection.
- **Fast Redirects (`302 Found`)**: Uses Redis cache-aside (`X-Cache: HIT/MISS`) with `Cache-Control: no-store` so expiration and analytics stay accurate.
- **Negative Caching**: Caches unknown short codes briefly (`60s`) to protect PostgreSQL from cache-penetration traffic.
- **Database Indexing for Scale**:
  - Unique B-tree index on `urls(short_code)` for $O(\log N)$ lookups across millions of records.
  - Partial index on `urls(expires_at) WHERE expires_at IS NOT NULL`.
  - Composite index on `click_events(short_code, clicked_at)` for fast per-link time-range analytics.
- **Expiration & Deactivation**: Supports relative (`expires_in_seconds`) or absolute (`expires_at`) expiration with TTL-clamped Redis caching and `410 Gone` responses once expired or deleted.
- **Non-Blocking Click Analytics**: Records click events and increments counters in FastAPI `BackgroundTasks` after sending the redirect response, exposing totals, 24h/7d counts, daily breakdown, top referrers, and recent clicks.
- **Atomic Redis Rate Limiting**: Lua-script fixed-window rate limiter per client IP (`X-Forwarded-For` aware) emitting `X-RateLimit-*` headers and `429 Too Many Requests` + `Retry-After`.

## Quick Start (Docker)

```bash
docker compose up --build
```

- Web UI: `http://localhost:8000/`
- Interactive Swagger Docs: `http://localhost:8000/docs`
- Health Check: `http://localhost:8000/health`

### Horizontal Scaling (Multiple API Replicas behind Nginx)

```bash
docker compose --profile distributed up --build --scale api=3
```

The load-balanced endpoint is available at `http://localhost:8080`.

## API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/api/v1/shorten` | Create a short URL (supports `custom_alias`, `expires_in_seconds`, `expires_at`) |
| `GET` | `/{short_code}` | Redirect (`302`) to original URL and record click analytics |
| `GET` | `/api/v1/urls/{short_code}` | Get URL metadata without incrementing click counts |
| `DELETE` | `/api/v1/urls/{short_code}` | Deactivate a short URL and evict from Redis |
| `GET` | `/api/v1/analytics/{short_code}` | Get click stats, 24h/7d totals, daily chart data, top referrers |
| `GET` | `/health` | Check PostgreSQL and Redis connectivity |

### Example Usage

```bash
# Shorten a URL
curl -X POST http://localhost:8000/api/v1/shorten \
  -H "Content-Type: application/json" \
  -d '{"url": "https://github.com", "custom_alias": "gh-home", "expires_in_seconds": 3600}'

# Follow redirect
curl -i http://localhost:8000/gh-home

# View analytics
curl http://localhost:8000/api/v1/analytics/gh-home
```

## Running Tests Locally

```bash
python -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest -v
```

## Standalone Local Dev Mode (Without Docker/Redis)

```powershell
$env:DATABASE_URL="sqlite+aiosqlite:///./shortener_dev.db"
$env:REDIS_URL="memory://"
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```
