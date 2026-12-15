from datetime import datetime, timedelta, timezone

from sqlalchemy import update

from app.models import URLRecord


async def test_health_and_homepage(test_env):
    client = test_env["client"]

    home_resp = await client.get("/")
    assert home_resp.status_code == 200
    assert "Shortly" in home_resp.text

    health_resp = await client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json() == {"status": "healthy", "postgres": "ok", "redis": "ok"}


async def test_shorten_url_and_metadata(test_env):
    client = test_env["client"]

    resp = await client.post(
        "/api/v1/shorten",
        json={"url": "https://example.com/docs/distributed-systems"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["short_code"]
    assert data["short_url"].endswith(f"/{data['short_code']}")
    assert data["original_url"] == "https://example.com/docs/distributed-systems"
    assert data["is_custom_alias"] is False

    meta_resp = await client.get(f"/api/v1/urls/{data['short_code']}")
    assert meta_resp.status_code == 200
    meta = meta_resp.json()
    assert meta["click_count"] == 0
    assert meta["is_active"] is True
    assert meta["is_expired"] is False


async def test_custom_alias_and_conflict(test_env):
    client = test_env["client"]

    first = await client.post(
        "/api/v1/shorten",
        json={"url": "https://fastapi.tiangolo.com", "custom_alias": "fastapi-docs"},
    )
    assert first.status_code == 201
    assert first.json()["short_code"] == "fastapi-docs"
    assert first.json()["is_custom_alias"] is True

    duplicate = await client.post(
        "/api/v1/shorten",
        json={"url": "https://other.example.com", "custom_alias": "fastapi-docs"},
    )
    assert duplicate.status_code == 409


async def test_reserved_alias_and_invalid_url_rejected(test_env):
    client = test_env["client"]

    reserved = await client.post(
        "/api/v1/shorten",
        json={"url": "https://example.com", "custom_alias": "health"},
    )
    assert reserved.status_code == 422

    bad_url = await client.post(
        "/api/v1/shorten",
        json={"url": "not-a-valid-url"},
    )
    assert bad_url.status_code == 422


async def test_url_expiration_returns_410_gone(test_env):
    client = test_env["client"]
    session_factory = test_env["session_factory"]

    created = await client.post(
        "/api/v1/shorten",
        json={
            "url": "https://example.com/temp",
            "custom_alias": "temp-link",
            "expires_in_seconds": 60,
        },
    )
    assert created.status_code == 201

    # Simulate time passing by backdating expires_at in DB and clearing cache.
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    async with session_factory() as db:
        await db.execute(
            update(URLRecord)
            .where(URLRecord.short_code == "temp-link")
            .values(expires_at=past)
        )
        await db.commit()
    await test_env["redis"].delete("url:temp-link")

    redirect_resp = await client.get("/temp-link", follow_redirects=False)
    assert redirect_resp.status_code == 410
