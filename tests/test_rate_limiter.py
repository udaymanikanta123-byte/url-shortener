from app.routes.urls import shorten_rate_limit


async def test_rate_limiter_enforces_limit_and_headers(test_env):
    client = test_env["client"]
    original_max = shorten_rate_limit.max_requests
    shorten_rate_limit.max_requests = 2

    try:
        r1 = await client.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/1"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r1.status_code == 201
        assert r1.headers["x-ratelimit-limit"] == "2"
        assert r1.headers["x-ratelimit-remaining"] == "1"

        r2 = await client.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/2"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r2.status_code == 201
        assert r2.headers["x-ratelimit-remaining"] == "0"

        r3 = await client.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/3"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r3.status_code == 429
        assert "retry-after" in r3.headers

        # A different client IP should have its own independent rate-limit bucket.
        other_ip = await client.post(
            "/api/v1/shorten",
            json={"url": "https://example.com/4"},
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        assert other_ip.status_code == 201
    finally:
        shorten_rate_limit.max_requests = original_max
