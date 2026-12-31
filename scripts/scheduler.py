"""
Runs the Dutching analyzer on a fixed schedule inside the Docker container.

Executes ``main.py --save-db`` every 30 minutes (aligned to :00/:30), but only
while the current time (Europe/Oslo) is between 12:00 and 23:00. It also
analyzes the next six dates once per local day, for a seven-day window including
today. API-Sports results are fetched once per day to stay within the
documented free-tier quota. External results are rechecked over a rolling
seven-day window and linked to NT events after each provider sync.
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import date, datetime, timedelta

import pytz

TZ = pytz.timezone("Europe/Oslo")
START_HOUR = 12
END_HOUR = 23
RESULT_LOOKBACK_DAYS = 7
UPCOMING_ANALYSIS_DAYS = 7
FD_RESULT_COMPETITIONS = [
    "PL", "SA", "FL1", "BL1", "PD", "ELC", "PPL", "CL", "EC",
]
API_SPORTS_COMPETITIONS = [
    "BL2", "EL1", "EL2", "NES", "EL", "ECL", "ENL", "DED", "EED",
    "BPL", "DSL", "TSL", "SWE", "BRA", "ARG", "MLS", "SPD2", "IB2",
]
RESULT_COMPETITIONS = FD_RESULT_COMPETITIONS + API_SPORTS_COMPETITIONS


def _in_window(now: datetime) -> bool:
    return START_HOUR <= now.hour <= END_HOUR


def _seconds_until_next_slot(now: datetime) -> float:
    if now.minute < 30:
        next_run = now.replace(minute=30, second=0, microsecond=0)
    else:
        next_run = (now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
    return (next_run - now).total_seconds()


def _should_sync_api_sports(last_sync_date: date | None, now: datetime) -> bool:
    return last_sync_date != now.date()


def _should_analyze_upcoming(
    last_analysis_date: date | None, now: datetime
) -> bool:
    return last_analysis_date != now.astimezone(TZ).date()


def _run(command: list[str]) -> None:
    subprocess.run(command, check=False)


def _analyze_upcoming(now: datetime) -> None:
    today = now.astimezone(TZ).date()
    for days_ahead in range(1, UPCOMING_ANALYSIS_DAYS):
        target_date = today + timedelta(days=days_ahead)
        print(f"[scheduler] analyzing upcoming events for {target_date}")
        _run([
            sys.executable,
            "main.py",
            "--date", target_date.isoformat(),
            "--save-db",
        ])


def _sync_results(include_api_sports: bool, now: datetime | None = None) -> None:
    now = now or datetime.now(TZ)
    date_to = now.astimezone(TZ).date()
    date_from = date_to - timedelta(days=RESULT_LOOKBACK_DAYS)
    date_args = ["--date-from", date_from.isoformat(), "--date-to", date_to.isoformat()]

    print("[scheduler] syncing Norsk Tipping results")
    _run([
        sys.executable,
        "scripts/sync_nt_results.py",
        "--lookback-hours", "72",
    ])

    print("[scheduler] syncing football-data.org results")
    _run([
        sys.executable,
        "scripts/sync_results.py",
        "--competition", *FD_RESULT_COMPETITIONS,
        *date_args,
        "--status", "FINISHED",
    ])

    if include_api_sports:
        print("[scheduler] syncing API-Sports results (daily quota)")
        _run([
            sys.executable,
            "scripts/sync_results.py",
            "--competition", *API_SPORTS_COMPETITIONS,
            *date_args,
        ])

    print("[scheduler] linking external results to NT events")
    _run([
        sys.executable,
        "scripts/link_events.py",
        *date_args,
    ])


def main() -> None:
    print(f"[scheduler] Started - running every 30 min between {START_HOUR:02d}:00 and {END_HOUR:02d}:00 (Europe/Oslo)")
    last_api_sports_sync_date = None
    last_upcoming_analysis_date = None
    while True:
        now = datetime.now(TZ)
        if _in_window(now):
            print(f"[scheduler] {now:%Y-%m-%d %H:%M} - running analysis")
            _run([
                sys.executable, "main.py", "--save-db",
            ])
            if _should_analyze_upcoming(last_upcoming_analysis_date, now):
                _analyze_upcoming(now)
                last_upcoming_analysis_date = now.astimezone(TZ).date()
            include_api_sports = _should_sync_api_sports(
                last_api_sports_sync_date, now
            )
            _sync_results(include_api_sports)
            if include_api_sports:
                last_api_sports_sync_date = now.date()
        else:
            print(f"[scheduler] {now:%Y-%m-%d %H:%M} - outside window, skipping")

        sleep_seconds = _seconds_until_next_slot(datetime.now(TZ))
        time.sleep(max(sleep_seconds, 1))


if __name__ == "__main__":
    main()
