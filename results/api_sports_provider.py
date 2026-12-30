"""Fetch and normalize match fixtures from the API-Sports Football API."""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from typing import Any

import requests


_BASE_URL = "https://v3.football.api-sports.io/fixtures"
_REQUEST_TIMEOUT = 30

FD_COMPETITION_CODES = frozenset({
    "PL", "SA", "FL1", "BL1", "PD", "ELC", "PPL", "CL", "EC",
})

# API-Sports league IDs. Competition codes and display names follow the
# mappings already used by the dashboard and scheduled result-sync scripts.
COMPETITION_LEAGUE_MAP = {
    "NES": 103,  # Norway: Eliteserien
    "EL": 3,     # UEFA Europa League
    "ECL": 848,  # UEFA Conference League
    "BL2": 79,   # Germany: 2. Bundesliga
    "EL1": 62,   # France: Ligue 2
    "EL2": 63,   # France: National (Ligue 3)
    "ENL": 41,   # England: League One
    "DED": 88,   # Netherlands: Eredivisie
    "EED": 42,   # England: League Two
    "BPL": 144,  # Belgium: First Division A
    "DSL": 119,  # Denmark: Superliga
    "TSL": 203,  # Turkey: Süper Lig
    "SWE": 113,  # Sweden: Allsvenskan
    "BRA": 71,   # Brazil: Serie A
    "ARG": 128,  # Argentina: Primera División
    "MLS": 253,  # United States: Major League Soccer
    "SPD2": 141,  # Spain: Segunda División
    "IB2": 136,  # Italy: Serie B
}

_CALENDAR_YEAR_COMPETITIONS = frozenset({"ARG", "BRA", "MLS", "NES", "SWE"})
_FINISHED_STATUSES = frozenset({"FT", "AET", "PEN", "AWD", "WO"})
_LIVE_STATUSES = frozenset({"1H", "HT", "2H", "ET", "BT", "P", "LIVE"})
_SCHEDULED_STATUSES = frozenset({"NS", "TBD"})
_CANCELLED_STATUSES = frozenset({"CANC", "ABD"})
_POSTPONED_STATUSES = frozenset({"PST", "SUSP", "INT"})


def _api_token() -> str:
    token = os.environ.get("API_SPORTS_TOKEN", "").strip()
    if not token:
        raise EnvironmentError("API_SPORTS_TOKEN environment variable is not set.")
    return token


def _parse_date(value: str | None, default: date) -> date:
    if value is None:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Invalid date {value!r}; expected YYYY-MM-DD.") from exc


def _seasons_for_range(
    competition_code: str,
    date_from: date,
    date_to: date,
) -> range:
    season_start_month = (
        1 if competition_code in _CALENDAR_YEAR_COMPETITIONS else 7
    )
    first_season = (
        date_from.year
        if date_from.month >= season_start_month
        else date_from.year - 1
    )
    last_season = (
        date_to.year
        if date_to.month >= season_start_month
        else date_to.year - 1
    )
    return range(first_season, last_season + 1)


def _request_fixtures(
    league_id: int,
    season: int,
    date_from: date,
    date_to: date,
    token: str,
) -> list[dict[str, Any]]:
    params = {
        "league": league_id,
        "season": season,
        "from": date_from.isoformat(),
        "to": date_to.isoformat(),
        "page": 1,
    }
    fixtures: list[dict[str, Any]] = []

    while True:
        response = requests.get(
            _BASE_URL,
            params=params,
            headers={"x-apisports-key": token, "Accept": "application/json"},
            timeout=_REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()

        errors = payload.get("errors")
        if errors:
            raise RuntimeError(f"API-Sports rejected the fixtures request: {errors}")

        page_fixtures = payload.get("response")
        if not isinstance(page_fixtures, list):
            raise ValueError("API-Sports response does not contain a fixtures list.")
        fixtures.extend(page_fixtures)

        paging = payload.get("paging") or {}
        current_page = int(paging.get("current", params["page"]))
        total_pages = int(paging.get("total", current_page))
        if current_page >= total_pages:
            return fixtures
        params["page"] = current_page + 1


def _finished_status(status: str) -> str:
    if status in _FINISHED_STATUSES:
        return "FINISHED"
    if status in _LIVE_STATUSES:
        return "IN_PLAY"
    if status in _SCHEDULED_STATUSES:
        return "SCHEDULED"
    if status in _CANCELLED_STATUSES:
        return "CANCELLED"
    if status in _POSTPONED_STATUSES:
        return "POSTPONED"
    return status


def _normalize_fixture(
    fixture: dict[str, Any],
    competition_code: str,
    fetched_at: str,
) -> dict[str, Any]:
    fixture_info = fixture.get("fixture") or {}
    teams = fixture.get("teams") or {}
    home = teams.get("home") or {}
    away = teams.get("away") or {}
    fixture_id = fixture_info.get("id")
    fixture_date = fixture_info.get("date")

    if fixture_id is None or fixture_date is None or not home.get("name") or not away.get("name"):
        raise ValueError("API-Sports fixture is missing its id, date, or team names.")

    try:
        utc_date = datetime.fromisoformat(
            fixture_date.replace("Z", "+00:00")
        ).astimezone(timezone.utc).isoformat()
    except (AttributeError, ValueError) as exc:
        raise ValueError(
            f"API-Sports fixture {fixture_id} has an invalid date."
        ) from exc

    status_info = fixture_info.get("status") or {}
    status = _finished_status(str(status_info.get("short") or "").upper())
    goals = fixture.get("goals") or {}

    return {
        "fd_match_id": int(fixture_id),
        "competition_code": competition_code,
        "utc_date": utc_date,
        "status": status,
        "home_name": home["name"],
        "away_name": away["name"],
        "home_goals": goals.get("home"),
        "away_goals": goals.get("away"),
        "season_start": None,
        "season_end": None,
        "last_updated": None,
        "fetched_at": fetched_at,
        "provider": "api-sports",
    }


def get_competition_fixtures(
    competition_code: str,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch fixtures for one mapped competition and return normalized rows."""
    code = competition_code.strip().upper()
    league_id = COMPETITION_LEAGUE_MAP.get(code)
    if league_id is None:
        raise ValueError(f"Unsupported API-Sports competition code: {code!r}.")

    today = datetime.now(timezone.utc).date()
    start = _parse_date(date_from, today)
    end = _parse_date(date_to, today)
    if start > end:
        raise ValueError("date_from must not be later than date_to.")

    token = _api_token()
    fetched_at = datetime.now(timezone.utc).isoformat()
    rows = []
    for season in _seasons_for_range(code, start, end):
        fixtures = _request_fixtures(league_id, season, start, end, token)
        rows.extend(
            _normalize_fixture(fixture, code, fetched_at)
            for fixture in fixtures
        )
    return rows
