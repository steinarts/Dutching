from unittest.mock import Mock

import pytest

from database import db_connection
from db import init_db
from results import api_sports_provider
from results_cache import upsert_normalized_rows
from scripts.scheduler import RESULT_COMPETITIONS


def _api_response(fixtures, current=1, total=1):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "errors": [],
        "response": fixtures,
        "paging": {"current": current, "total": total},
    }
    return response


def _fixture(fixture_id, status, goals):
    return {
        "fixture": {
            "id": fixture_id,
            "date": "2026-03-15T15:00:00+00:00",
            "status": {"short": status},
        },
        "teams": {
            "home": {"name": "Home FC"},
            "away": {"name": "Away FC"},
        },
        "goals": goals,
    }


def test_scheduler_competitions_are_assigned_to_a_provider():
    supported = (
        api_sports_provider.FD_COMPETITION_CODES
        | api_sports_provider.COMPETITION_LEAGUE_MAP.keys()
    )

    assert set(RESULT_COMPETITIONS) <= supported


def test_get_fixtures_uses_season_and_normalizes_results(monkeypatch):
    monkeypatch.setenv("API_SPORTS_TOKEN", "test-token")
    response = _api_response([
        _fixture(12345, "FT", {"home": 2, "away": 1}),
        _fixture(12346, "NS", {"home": None, "away": None}),
    ])
    requests = Mock(return_value=response)
    monkeypatch.setattr(api_sports_provider.requests, "get", requests)

    rows = api_sports_provider.get_competition_fixtures(
        "ENL",
        date_from="2026-03-15",
        date_to="2026-03-15",
    )

    assert requests.call_args.kwargs["headers"]["x-apisports-key"] == "test-token"
    assert requests.call_args.kwargs["params"] == {
        "league": 41,
        "season": 2025,
        "from": "2026-03-15",
        "to": "2026-03-15",
        "page": 1,
    }
    assert rows[0] == {
        "fd_match_id": 12345,
        "competition_code": "ENL",
        "utc_date": "2026-03-15T15:00:00+00:00",
        "status": "FINISHED",
        "home_name": "Home FC",
        "away_name": "Away FC",
        "home_goals": 2,
        "away_goals": 1,
        "season_start": None,
        "season_end": None,
        "last_updated": None,
        "fetched_at": rows[0]["fetched_at"],
        "provider": "api-sports",
    }
    assert rows[1]["status"] == "SCHEDULED"
    assert rows[1]["home_goals"] is None


def test_normalized_fixtures_persist_to_postgres(postgres_database, monkeypatch):
    monkeypatch.setenv("API_SPORTS_TOKEN", "test-token")
    response = _api_response([
        _fixture(12345, "FT", {"home": 2, "away": 1}),
    ])
    monkeypatch.setattr(api_sports_provider.requests, "get", Mock(return_value=response))
    rows = api_sports_provider.get_competition_fixtures(
        "ENL",
        date_from="2026-03-15",
        date_to="2026-03-15",
    )

    with db_connection(postgres_database) as conn:
        init_db(conn)
        assert upsert_normalized_rows(conn, rows) == 1
        stored = conn.execute(
            "SELECT status, home_goals, away_goals, provider "
            "FROM fd_matches WHERE fd_match_id = ?",
            (12345,),
        ).fetchone()

    assert tuple(stored) == ("FINISHED", 2, 1, "api-sports")


def test_get_fixtures_fetches_each_league_season_in_date_range(monkeypatch):
    monkeypatch.setenv("API_SPORTS_TOKEN", "test-token")
    requests = Mock(side_effect=[
        _api_response([]),
        _api_response([]),
    ])
    monkeypatch.setattr(api_sports_provider.requests, "get", requests)

    api_sports_provider.get_competition_fixtures(
        "ENL",
        date_from="2026-06-30",
        date_to="2026-07-02",
    )

    assert [
        call.kwargs["params"]["season"]
        for call in requests.call_args_list
    ] == [2025, 2026]


def test_api_error_is_reported(monkeypatch):
    monkeypatch.setenv("API_SPORTS_TOKEN", "test-token")
    response = _api_response([])
    response.json.return_value = {
        "errors": {"requests": "Daily request limit reached"},
        "response": [],
        "paging": {"current": 1, "total": 1},
    }
    requests = Mock(return_value=response)
    monkeypatch.setattr(api_sports_provider.requests, "get", requests)

    with pytest.raises(RuntimeError, match="Daily request limit reached"):
        api_sports_provider.get_competition_fixtures(
            "ENL",
            date_from="2026-03-15",
            date_to="2026-03-15",
        )


def test_missing_token_and_unknown_code_fail_before_request(monkeypatch):
    monkeypatch.delenv("API_SPORTS_TOKEN", raising=False)
    requests = Mock()
    monkeypatch.setattr(api_sports_provider.requests, "get", requests)

    with pytest.raises(ValueError, match="Unsupported API-Sports competition"):
        api_sports_provider.get_competition_fixtures("UNKNOWN")
    with pytest.raises(EnvironmentError, match="API_SPORTS_TOKEN"):
        api_sports_provider.get_competition_fixtures("ENL")
    requests.assert_not_called()
