from dashboard import app as dashboard


def test_database_backed_dashboard_routes_work_on_postgres(
    postgres_database, monkeypatch
):
    monkeypatch.setattr(dashboard, "_DATABASE_URL", postgres_database)
    client = dashboard.app.test_client()
    routes = (
        "/api/alerts",
        "/api/performance",
        "/api/per-market",
        "/api/per-league",
        "/api/strategy/U25_POISSON_V2_1",
        "/api/segment-chart",
        "/api/ou-analysis",
        "/api/ou-analysis/matches",
        "/api/per-league/PL/markets",
        "/api/per-league/PL/markets/matches?type=OU",
        "/api/per-market/matches?type=OU",
        "/api/bankroll",
        "/api/calibration",
        "/api/upcoming",
        "/api/odds-history/not-an-event",
        "/api/clv",
    )

    for route in routes:
        response = client.get(route)
        assert response.status_code < 500, (
            f"{route} returned {response.status_code}: "
            f"{response.get_data(as_text=True)}"
        )
