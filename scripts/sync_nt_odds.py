"""
Sync Norsk Tipping FBL odds into the local dutching.db.

Fetches all events and their markets/selections for the requested date via the
NT API, then persists them to the local SQLite database:

  events       – one row per event (INSERT OR REPLACE)
  markets      – one row per market per event (INSERT OR REPLACE)
  selections   – one row per selection, current odds always up to date
  odds_history – one new row per selection per run (accumulating time-series)

Designed to run frequently (every 5 minutes via cron/Task Scheduler) so that
poisson_analyze.py always has fresh, locally-cached odds to work with.

Usage
-----
    python scripts/sync_nt_odds.py
    python scripts/sync_nt_odds.py --date 2026-03-10
    python scripts/sync_nt_odds.py --verbose
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, date, timezone
from pathlib import Path

# Allow importing project-level modules when called as a script.
sys.path.insert(0, str(Path(__file__).parent.parent))

# Force UTF-8 output on Windows for Norwegian team/market names.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import pytz

from api_client import fetch_events_with_markets
from db import db_connection, init_db, save_event_full

OSLO_TZ = pytz.timezone("Europe/Oslo")

_DEFAULT_DB  = str(Path(__file__).parent.parent / "dutching.db")
_DEFAULT_LOG = Path(__file__).parent.parent / "logs" / "sync_nt_odds.log"


# ── argument parsing ────────────────────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync Norsk Tipping FBL odds to local SQLite database"
    )
    parser.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        help="Date to sync (default: today in Europe/Oslo timezone)",
    )
    parser.add_argument(
        "--dutching-db",
        metavar="PATH",
        default=_DEFAULT_DB,
        help=f"SQLite database path (default: {_DEFAULT_DB})",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--log-file",
        metavar="PATH",
        default=str(_DEFAULT_LOG),
        help=f"Append-mode log file (default: {_DEFAULT_LOG})",
    )
    return parser.parse_args()


def resolve_date(date_str: str | None) -> date:
    if date_str:
        try:
            return datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            sys.exit(f"Invalid date format '{date_str}'. Use YYYY-MM-DD.")
    return datetime.now(OSLO_TZ).date()


# ── main ────────────────────────────────────────────────────────────────────────────────

def _write_log(log_path: str, line: str) -> None:
    """Append one timestamped line to the log file, creating parent dirs if needed."""
    p = Path(log_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with p.open("a", encoding="utf-8") as f:
        f.write(f"{ts}  {line}\n")


def main() -> None:
    args = parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )

    for_date = resolve_date(args.date)
    print(f"\nSync NT odds — {for_date.isoformat()}")
    print("Fetching events from Norsk Tipping API ...")

    events = fetch_events_with_markets(for_date)
    if not events:
        msg = f"WARN  date={for_date}  no events returned by API"
        print("No events returned by API.")
        _write_log(args.log_file, msg)
        return

    n_markets    = sum(len(e.markets) for e in events)
    n_selections = sum(len(m.selections) for e in events for m in e.markets)
    print(
        f"Received {len(events)} event(s), "
        f"{n_markets} market(s), "
        f"{n_selections} selection(s)."
    )
    print(f"Saving to {args.dutching_db} ...")

    saved = 0
    errors: list[tuple[str, str]] = []

    with db_connection(args.dutching_db) as conn:
        init_db(conn)
        for event in events:
            try:
                save_event_full(conn, event)
                saved += 1
            except Exception as exc:
                logging.exception("Failed to save event %s", event.event_id)
                errors.append((event.event_name, str(exc)))

    print(f"Saved {saved}/{len(events)} event(s).")
    print("odds_history snapshot appended.")
    if errors:
        print(f"Errors ({len(errors)}):")
        for name, msg in errors:
            print(f"  - {name}: {msg}")

    # ── log summary ───────────────────────────────────────────────────────────
    status = "OK " if not errors else "ERR"
    summary = (
        f"{status}  date={for_date}"
        f"  events={saved}/{len(events)}"
        f"  markets={n_markets}"
        f"  selections={n_selections}"
    )
    if errors:
        summary += "  errors=" + ";".join(f"{n}: {m}" for n, m in errors)
    _write_log(args.log_file, summary)


if __name__ == "__main__":
    main()
