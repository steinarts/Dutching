from datetime import date, datetime

from scripts import scheduler
from scripts.scheduler import (
    _should_analyze_upcoming,
    _should_sync_api_sports,
)


def test_api_sports_sync_is_limited_to_once_per_local_day():
    today = date(2026, 12, 30)

    assert _should_sync_api_sports(None, datetime(2026, 12, 30, 12, 0))
    assert not _should_sync_api_sports(today, datetime(2026, 12, 30, 18, 30))
    assert _should_sync_api_sports(today, datetime(2026, 12, 31, 12, 0))


def test_result_sync_rechecks_seven_days_and_links_after_provider_sync(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "_run", lambda command: calls.append(command))
    now = scheduler.TZ.localize(datetime(2026, 12, 30, 12, 0))

    scheduler._sync_results(include_api_sports=False, now=now)

    assert [command[1] for command in calls] == [
        "scripts/sync_nt_results.py",
        "scripts/sync_results.py",
        "scripts/link_events.py",
    ]
    assert calls[1][calls[1].index("--date-from"):] == [
        "--date-from", "2026-12-23", "--date-to", "2026-12-30",
        "--status", "FINISHED",
    ]
    assert calls[2][2:] == [
        "--date-from", "2026-12-23", "--date-to", "2026-12-30",
    ]


def test_upcoming_analysis_runs_once_per_local_day():
    today = date(2026, 12, 30)
    first_run = scheduler.TZ.localize(datetime(2026, 12, 30, 12, 0))
    later_run = scheduler.TZ.localize(datetime(2026, 12, 30, 18, 30))
    next_day = scheduler.TZ.localize(datetime(2026, 12, 31, 12, 0))

    assert _should_analyze_upcoming(None, first_run)
    assert not _should_analyze_upcoming(today, later_run)
    assert _should_analyze_upcoming(today, next_day)


def test_upcoming_analysis_checks_the_next_six_dates(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "_run", lambda command: calls.append(command))
    now = scheduler.TZ.localize(datetime(2026, 12, 30, 12, 0))

    scheduler._analyze_upcoming(now)

    assert [command[command.index("--date") + 1] for command in calls] == [
        "2026-12-31",
        "2027-01-01",
        "2027-01-02",
        "2027-01-03",
        "2027-01-04",
        "2027-01-05",
    ]
    assert all(command[-1] == "--save-db" for command in calls)
