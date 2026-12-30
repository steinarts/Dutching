"""
CLI: Link NT events (already in DB) to football-data.org / API-Sports matches.

Reads events from the events table and calls match_results.get_or_link()
for each one that doesn't already have a link.

Usage
-----
    python scripts/link_events.py --date 2026-03-07
    python scripts/link_events.py --date-from 2026-03-07 --date-to 2026-03-08
    python scripts/link_events.py --date-from 2026-03-01 --date-to 2026-03-31 --verbose
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from db import db_connection, init_db
from models import Event
from match_results import link_nt_event_to_fd_match
from results_cache import get_result_for_event


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Link NT events to football-data.org / API-Sports matches"
    )
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--date", metavar="YYYY-MM-DD")
    grp.add_argument("--date-from", metavar="YYYY-MM-DD")
    parser.add_argument("--date-to", metavar="YYYY-MM-DD")
    parser.add_argument("--db", metavar="URL", help="PostgreSQL connection URL (default: DATABASE_URL)")
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help=(
            "Enable INFO logging (shows each link created). "
            "Without this flag, WARNING logs are still shown for unmatched events."
        ),
    )
    parser.add_argument(
        "--relink",
        action="store_true",
        help="Re-run matching even for events that already have a link.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )

    date_from = args.date or args.date_from
    date_to   = args.date or args.date_to or date_from

    with db_connection(args.db) as conn:
        init_db(conn)

        sql = "SELECT event_id, event_name, start_time FROM events WHERE 1=1"
        params: list = []
        if date_from:
            sql += " AND start_time >= ?"
            params.append(date_from)
        if date_to:
            next_day = (date.fromisoformat(date_to) + timedelta(days=1)).isoformat()
            sql += " AND start_time < ?"
            params.append(next_day)
        sql += " ORDER BY start_time"

        rows = conn.execute(sql, params).fetchall()
        print(f"Linking {len(rows)} event(s) [{date_from} - {date_to}] ...")

        linked = already_linked = no_match = 0

        for event_id, event_name, start_time in rows:
            event = Event(
                event_id=event_id,
                event_name=event_name,
                start_time=start_time,
            )

            if not args.relink:
                # Check cache first — skip if already linked
                cached = get_result_for_event(conn, event_id)
                if cached is not None:
                    already_linked += 1
                    continue

            result = link_nt_event_to_fd_match(conn, event)
            if result:
                linked += 1
            else:
                no_match += 1

        print(
            f"  Newly linked : {linked}"
            f"  |  No match  : {no_match}"
            f"  |  Already linked: {already_linked}"
        )
        print(f"  Total linked in DB: {linked + already_linked}")


if __name__ == "__main__":
    main()
