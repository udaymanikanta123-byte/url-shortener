from app.services.url_service import NOT_FOUND_SENTINEL


async def test_redis_cache_hit_miss_and_invalidation(test_env):
    client = test_env["client"]
    redis = test_env["redis"]

    created = await client.post(
        "/api/v1/shorten",
        json={"url": "https://redis.io/docs", "custom_alias": "redis-docs"},
    )
    assert created.status_code == 201

    # Cache was warmed on creation -> first redirect should be X-Cache: HIT.
    hit_resp = await client.get("/redis-docs", follow_redirects=False)
    assert hit_resp.status_code == 302
    assert hit_resp.headers["location"] == "https://redis.io/docs"
    assert hit_resp.headers["x-cache"] == "HIT"
    assert hit_resp.headers["cache-control"] == "no-store"

    # Evict key manually to verify DB fallback -> X-Cache: MISS, then re-warmed HIT.
    await redis.delete("url:redis-docs")
    miss_resp = await client.get("/redis-docs", follow_redirects=False)
    assert miss_resp.status_code == 302
    assert miss_resp.headers["x-cache"] == "MISS"

    second_hit = await client.get("/redis-docs", follow_redirects=False)
    assert second_hit.status_code == 302
    assert second_hit.headers["x-cache"] == "HIT"

    # Delete/deactivate URL -> evicts Redis cache and returns 410 Gone on redirect.
    del_resp = await client.delete("/api/v1/urls/redis-docs")
    assert del_resp.status_code == 204
    assert await redis.get("url:redis-docs") is None

    gone_resp = await client.get("/redis-docs", follow_redirects=False)
    assert gone_resp.status_code == 410


async def test_negative_caching_for_missing_codes(test_env):
    client = test_env["client"]
    redis = test_env["redis"]

    not_found = await client.get("/does-not-exist", follow_redirects=False)
    assert not_found.status_code == 404
    assert await redis.get("url:does-not-exist") == NOT_FOUND_SENTINEL

    # Subsequent lookup hits negative cache directly.
    cached_not_found = await client.get("/does-not-exist", follow_redirects=False)
    assert cached_not_found.status_code == 404

    # Registering that code as a custom alias overwrites negative cache immediately.
    created = await client.post(
        "/api/v1/shorten",
        json={"url": "https://example.com/claimed", "custom_alias": "does-not-exist"},
    )
    assert created.status_code == 201

    live_resp = await client.get("/does-not-exist", follow_redirects=False)
    assert live_resp.status_code == 302
    assert live_resp.headers["location"] == "https://example.com/claimed"
