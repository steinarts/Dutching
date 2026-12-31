"""
Norsk Tipping Dutching Analyzer
================================
Finds dutching relations between Correct Score markets and
Over/Under, Result+OU, and BTTS markets for FBL events.

Usage
-----
    python main.py                    # today's events
    python main.py --date 2025-03-10  # specific date
    python main.py --date 2025-03-10 --min-edge 0.03
    python main.py --date 2025-03-10 --save-db
    python main.py --verbose          # show debug logging
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, date

# Force UTF-8 output on Windows to handle Norwegian characters
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import pytz

from api_client import fetch_events_with_markets
from reporter import print_summary
from rules import analyze_event

OSLO_TZ = pytz.timezone("Europe/Oslo")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find dutching opportunities in Norsk Tipping football odds"
    )
    parser.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        help="Date to analyse (default: today in Europe/Oslo timezone)",
    )
    parser.add_argument(
        "--min-edge",
        type=float,
        default=0.02,
        metavar="FLOAT",
        help="Minimum edge to report (default: 0.02 = 2%%)",
    )
    parser.add_argument(
        "--max-edge",
        type=float,
        default=0.30,
        metavar="FLOAT",
        help="Maximum edge to report (default: 0.30 = 30%%). Findings above this"
             " threshold typically reflect thin/inconsistent markets.",
    )
    parser.add_argument(
        "--save-db",
        nargs="?",
        const="",
        metavar="URL",
        help="Persist results to PostgreSQL (default: DATABASE_URL; optionally supply a URL)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    return parser.parse_args()


def resolve_date(date_str: str | None) -> date:
    if date_str:
        try:
            return datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            sys.exit(f"Invalid date format '{date_str}'. Use YYYY-MM-DD.")
    return datetime.now(OSLO_TZ).date()


def main() -> None:
    args = parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )

    for_date = resolve_date(args.date)
    print(f"\nFetching Norsk Tipping FBL events for {for_date.isoformat()} ...")

    events = fetch_events_with_markets(for_date)
    if not events:
        print("No events found.")
        return

    print(f"Analysing {len(events)} events ...")

    all_findings = []
    for event in events:
        findings = analyze_event(event, min_edge=args.min_edge, max_edge=args.max_edge)
        all_findings.extend(findings)

    print_summary(all_findings, min_edge=args.min_edge, max_edge=args.max_edge)

    if args.save_db is not None:
        _persist(args.save_db or None, events, all_findings)


def _persist(database_url: str | None, events, findings) -> None:
    try:
        from db import db_connection, init_db, save_event_full, save_findings_batch, enrich_findings_u25_v2, enrich_findings_negbin, apply_negbin_k_filter

        print(f"\nSaving results to {database_url or 'DATABASE_URL'} ...")
        with db_connection(database_url) as conn:
            init_db(conn)
            for event in events:
                save_event_full(conn, event)
            findings = enrich_findings_u25_v2(conn, findings)
            findings = enrich_findings_negbin(conn, findings)
            findings = apply_negbin_k_filter(findings)
            save_findings_batch(conn, findings)
        print(
            f"Saved {len(events)} event(s) and "
            f"{len(findings)} finding(s) to PostgreSQL"
        )
    except Exception as exc:
        print(f"Warning: could not save to database: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
