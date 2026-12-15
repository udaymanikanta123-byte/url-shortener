async def test_click_analytics_recording_and_aggregation(test_env):
    client = test_env["client"]

    created = await client.post(
        "/api/v1/shorten",
        json={"url": "https://postgresql.org/docs", "custom_alias": "pg-docs"},
    )
    assert created.status_code == 201

    # Simulate 3 redirects with different referers & user agents.
    for referer in ["https://news.ycombinator.com", "https://news.ycombinator.com", "https://google.com"]:
        resp = await client.get(
            "/pg-docs",
            headers={"referer": referer, "user-agent": "pytest-agent/1.0"},
            follow_redirects=False,
        )
        assert resp.status_code == 302

    analytics_resp = await client.get("/api/v1/analytics/pg-docs")
    assert analytics_resp.status_code == 200
    analytics = analytics_resp.json()

    assert analytics["short_code"] == "pg-docs"
    assert analytics["total_clicks"] == 3
    assert analytics["clicks_last_24h"] == 3
    assert analytics["clicks_last_7d"] == 3
    assert len(analytics["daily_clicks"]) == 1
    assert analytics["daily_clicks"][0]["clicks"] == 3
    assert analytics["top_referrers"][0] == {
        "referer": "https://news.ycombinator.com",
        "clicks": 2,
    }
    assert len(analytics["recent_clicks"]) == 3
