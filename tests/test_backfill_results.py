import sqlite3
from unittest.mock import Mock

from scripts import backfill_results


def test_unresolved_event_query_excludes_already_resolved_and_future_events():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE events (
            event_id TEXT, event_name TEXT, start_time TEXT, tournament_name TEXT
        );
        CREATE TABLE nt_results (event_id TEXT);
        CREATE TABLE nt_event_result_link (nt_event_id TEXT, fd_match_id INTEGER);
        CREATE TABLE fd_matches (
            fd_match_id INTEGER, status TEXT, home_goals INTEGER, away_goals INTEGER
        );
        CREATE TABLE findings (event_id TEXT);
        CREATE TABLE value_bets (event_id TEXT);
        INSERT INTO events VALUES
            ('open', 'Home - Away', '2026-11-06T20:00:00+00:00', 'England - Premier League'),
            ('nt', 'Home - Away', '2026-11-06T20:00:00+00:00', 'England - Premier League'),
            ('fd', 'Home - Away', '2026-11-06T20:00:00+00:00', 'England - Premier League'),
            ('future', 'Home - Away', '2026-12-30T20:00:00+00:00', 'England - Premier League');
        INSERT INTO nt_results VALUES ('nt');
        INSERT INTO fd_matches VALUES (1, 'FINISHED', 2, 1);
        INSERT INTO nt_event_result_link VALUES ('fd', 1);
    """)

    events = backfill_results._unresolved_events(
        conn, date_from="2026-11-01", date_to="2026-12-29"
    )

    assert [event["event_id"] for event in events] == ["open"]


def test_backfill_plan_groups_supported_leagues_and_reports_unsupported():
    events = [
        {
            "event_id": "pl-1",
            "event_name": "Everton - Coventry",
            "start_time": "2026-11-06T20:00:00+00:00",
            "tournament_name": "England - Premier League",
        },
        {
            "event_id": "mls-1",
            "event_name": "Home - Away",
            "start_time": "2026-10-01T20:00:00+00:00",
            "tournament_name": "MLS - USA",
        },
        {
            "event_id": "cup-1",
            "event_name": "Home - Away",
            "start_time": "2026-10-01T20:00:00+00:00",
            "tournament_name": "EFL Cup - England",
        },
    ]

    grouped, unsupported = backfill_results.build_plan(events)

    assert [event["event_id"] for event in grouped["PL"]] == ["pl-1"]
    assert [event["event_id"] for event in grouped["MLS"]] == ["mls-1"]
    assert [event["event_id"] for event in unsupported["EFL Cup - England"]] == [
        "cup-1",
    ]


def test_backfill_competition_mapping_only_uses_configured_providers():
    assert set(backfill_results._TOURNAMENT_CODES.values()) <= (
        backfill_results._SUPPORTED_CODES
    )


def test_backfill_uses_football_data_for_fd_competition(monkeypatch):
    conn = Mock()
    matches = [{"id": 123}]
    get_matches = Mock(return_value=matches)
    upsert = Mock(return_value=1)
    monkeypatch.setattr(backfill_results, "get_matches", get_matches)
    monkeypatch.setattr(backfill_results, "upsert_matches", upsert)

    stored = backfill_results._sync_competition(
        conn, "PL", "2026-11-06", "2026-11-06"
    )

    assert stored == 1
    get_matches.assert_called_once_with(
        competition_code="PL",
        date_from="2026-11-06",
        date_to="2026-11-06",
        status="FINISHED",
    )
    upsert.assert_called_once_with(conn, "PL", matches)


def test_backfill_uses_api_sports_for_mapped_competition(monkeypatch):
    conn = Mock()
    rows = [{"fd_match_id": 321}]
    get_fixtures = Mock(return_value=rows)
    upsert = Mock(return_value=1)
    monkeypatch.setattr(
        backfill_results, "get_competition_fixtures", get_fixtures
    )
    monkeypatch.setattr(backfill_results, "upsert_normalized_rows", upsert)

    stored = backfill_results._sync_competition(
        conn, "MLS", "2026-10-01", "2026-10-31"
    )

    assert stored == 1
    get_fixtures.assert_called_once_with(
        competition_code="MLS",
        date_from="2026-10-01",
        date_to="2026-10-31",
    )
    upsert.assert_called_once_with(conn, rows)
