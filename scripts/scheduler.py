"""
Runs the Dutching analyzer on a fixed schedule inside the Docker container.

Executes ``main.py --save-db`` every 30 minutes (aligned to :00/:30), but only
while the current time (Europe/Oslo) is between 12:00 and 23:00.
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timedelta

import pytz

TZ = pytz.timezone("Europe/Oslo")
START_HOUR = 12
END_HOUR = 23
DB_PATH = "/app/data/dutching.db"
RESULT_COMPETITIONS = [
    "PL", "SA", "FL1", "BL1", "PD", "ELC", "PPL", "CL", "EC",
    "BL2", "EL1", "EL2", "NES", "EL", "ECL", "ENL", "DED", "EED",
    "BPL", "DSL", "TSL", "SWE", "BRA", "ARG", "MLS", "SPD2", "IB2",
]


def _in_window(now: datetime) -> bool:
    return START_HOUR <= now.hour <= END_HOUR


def _seconds_until_next_slot(now: datetime) -> float:
    if now.minute < 30:
        next_run = now.replace(minute=30, second=0, microsecond=0)
    else:
        next_run = (now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
    return (next_run - now).total_seconds()


def _run(command: list[str]) -> None:
    subprocess.run(command, check=False)


def _sync_results() -> None:
    date_to = datetime.now(TZ).date()
    date_from = date_to - timedelta(days=2)
    date_args = ["--date-from", date_from.isoformat(), "--date-to", date_to.isoformat()]

    print("[scheduler] syncing Norsk Tipping results")
    _run([
        sys.executable,
        "scripts/sync_nt_results.py",
        "--db", DB_PATH,
        "--lookback-hours", "72",
    ])

    print("[scheduler] syncing FD/API-Sports results")
    _run([
        sys.executable,
        "scripts/sync_results.py",
        "--competition", *RESULT_COMPETITIONS,
        *date_args,
        "--status", "FINISHED",
        "--db", DB_PATH,
    ])


def main() -> None:
    print(f"[scheduler] Started - running every 30 min between {START_HOUR:02d}:00 and {END_HOUR:02d}:00 (Europe/Oslo)")
    while True:
        now = datetime.now(TZ)
        if _in_window(now):
            print(f"[scheduler] {now:%Y-%m-%d %H:%M} - running analysis")
            _run([
                sys.executable, "main.py", "--save-db", DB_PATH,
            ])
            _sync_results()
        else:
            print(f"[scheduler] {now:%Y-%m-%d %H:%M} - outside window, skipping")

        sleep_seconds = _seconds_until_next_slot(datetime.now(TZ))
        time.sleep(max(sleep_seconds, 1))


if __name__ == "__main__":
    main()
