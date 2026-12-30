"""
Backfill historical events that have no result from any provider.

Run without --execute first to review the provider/date-range plan. The
execution is idempotent and can be rerun after API errors or quota limits.

    python scripts/backfill_results.py
    python scripts/backfill_results.py --date-from 2026-08-01 --date-to 2026-11-30
    python scripts/backfill_results.py --execute
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pytz

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from db import db_connection
from football_data_api import get_matches
from match_results import link_nt_event_to_fd_match
from models import Event
from results.api_sports_provider import (
    COMPETITION_LEAGUE_MAP,
    FD_COMPETITION_CODES,
    get_competition_fixtures,
)
from results_cache import upsert_matches, upsert_normalized_rows


_SUPPORTED_CODES = frozenset(FD_COMPETITION_CODES) | frozenset(
    COMPETITION_LEAGUE_MAP
)
_TOURNAMENT_CODES = {
    "premier league": "PL",
    "england - premier league": "PL",
    "championship": "ELC",
    "england - championship": "ELC",
    "england - league one": "ENL",
    "england - league two": "EED",
    "bundesliga": "BL1",
    "tyskland - bundesliga": "BL1",
    "2. bundesliga - germany": "BL2",
    "la liga": "PD",
    "spania - primera division": "PD",
    "serie a - italy": "SA",
    "frankrike - ligue 1": "FL1",
    "frankrike -  ligue 2": "EL1",
    "ligue 3 - france": "EL2",
    "serie b - italy": "IB2",
    "netherlands - eredivisie": "DED",
    "nederland - eredivisie": "DED",
    "liga portugal - portugal": "PPL",
    "belgia - first division a": "BPL",
    "superliga - denmark": "DSL",
    "tyrkia - super lig": "TSL",
    "sverige - allsvenskan": "SWE",
    "norge - eliteserien": "NES",
    "brasil - serie a": "BRA",
    "primera lpf - argentina": "ARG",
    "mls - usa": "MLS",
    "spain - segunda division": "SPD2",
    "spania - laliga 2": "SPD2",
    "internasjonal klubb - uefa champions league": "CL",
    "champions league": "CL",
    "internasjonal klubb - uefa europa league": "EL",
    "uefa europa league": "EL",
    "internasjonal klubb - uefa conference league": "ECL",
    "uefa conference league - europe": "ECL",
    "uefa conference league": "ECL",
}


def build_plan(
    events: list[dict],
) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """Group unresolved events by configured provider code and unknown league."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    unsupported: dict[str, list[dict]] = defaultdict(list)

    for event in events:
        tournament = (event.get("tournament_name") or "").strip()
        code = _TOURNAMENT_CODES.get(tournament.casefold())
        if code in _SUPPORTED_CODES:
            grouped[code].append(event)
        else:
            unsupported[tournament or "(empty tournament)"].append(event)

    return dict(grouped), dict(unsupported)


def _event_date_range(events: list[dict]) -> tuple[str, str]:
    dates = [event["start_time"][:10] for event in events]
    return min(dates), max(dates)


def _unresolved_events(
    conn,
    date_from: str | None,
    date_to: str,
) -> list[dict]:
    sql = """
        SELECT e.event_id, e.event_name, e.start_time, e.tournament_name
        FROM events e
        WHERE NOT EXISTS (
              SELECT 1 FROM nt_results nr WHERE nr.event_id = e.event_id
          )
          AND NOT EXISTS (
              SELECT 1
              FROM nt_event_result_link l
              JOIN fd_matches m ON m.fd_match_id = l.fd_match_id
              WHERE l.nt_event_id = e.event_id
                AND m.status = 'FINISHED'
                AND m.home_goals IS NOT NULL
                AND m.away_goals IS NOT NULL
          )
          AND SUBSTR(e.start_time, 1, 10) <= ?
    """
    params: list[str] = [date_to]
    if date_from:
        sql += " AND SUBSTR(e.start_time, 1, 10) >= ?"
        params.append(date_from)
    sql += " ORDER BY e.start_time"
    columns = ("event_id", "event_name", "start_time", "tournament_name")
    return [
        {column: row[column] for column in columns}
        for row in conn.execute(sql, params).fetchall()
    ]


def _sync_competition(conn, code: str, date_from: str, date_to: str) -> int:
    if code in FD_COMPETITION_CODES:
        matches = get_matches(
            competition_code=code,
            date_from=date_from,
            date_to=date_to,
            status="FINISHED",
        )
        return upsert_matches(conn, code, matches)

    rows = get_competition_fixtures(
        competition_code=code,
        date_from=date_from,
        date_to=date_to,
    )
    return upsert_normalized_rows(conn, rows)


def _parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "expected a date in YYYY-MM-DD format"
        ) from exc


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill results for historical events using "
            "configured football result providers."
        )
    )
    parser.add_argument(
        "--date-from",
        metavar="YYYY-MM-DD",
        type=_parse_iso_date,
    )
    parser.add_argument(
        "--date-to",
        metavar="YYYY-MM-DD",
        type=_parse_iso_date,
        help="Inclusive end date; defaults to yesterday.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Fetch and store results. Without this flag, only show the plan.",
    )
    parser.add_argument(
        "--db",
        metavar="URL",
        help="PostgreSQL connection URL (default: DATABASE_URL)",
    )
    args = parser.parse_args()
    yesterday = (
        datetime.now(pytz.timezone("Europe/Oslo")).date() - timedelta(days=1)
    )
    args.date_to = args.date_to or yesterday
    if args.date_to > yesterday:
        parser.error("--date-to must be before today; this command is for history.")
    if args.date_from and args.date_from > args.date_to:
        parser.error("--date-from must be on or before --date-to.")
    return args


def main() -> None:
    args = parse_args()
    date_from = args.date_from.isoformat() if args.date_from else None
    date_to = args.date_to.isoformat()

    with db_connection(args.db) as conn:
        events = _unresolved_events(conn, date_from, date_to)
        grouped, unsupported = build_plan(events)

        print(
            f"Unresolved historical events: {len(events)} "
            f"through {date_to}"
        )
        for code, code_events in sorted(grouped.items()):
            start, end = _event_date_range(code_events)
            provider = (
                "football-data.org"
                if code in FD_COMPETITION_CODES else "API-Sports"
            )
            print(
                f"  {code} ({provider}): {len(code_events)} event(s), "
                f"{start} to {end}"
            )
        for tournament, tournament_events in sorted(unsupported.items()):
            print(
                f"  SKIP {tournament}: {len(tournament_events)} event(s); "
                "no configured provider mapping"
            )

        if not args.execute:
            print("Dry run only. Add --execute to fetch and store results.")
            return

        required_tokens = []
        if any(code in FD_COMPETITION_CODES for code in grouped):
            if not os.environ.get("FOOTBALL_DATA_TOKEN", "").strip():
                required_tokens.append("FOOTBALL_DATA_TOKEN")
        if any(code in COMPETITION_LEAGUE_MAP for code in grouped):
            if not os.environ.get("API_SPORTS_TOKEN", "").strip():
                required_tokens.append("API_SPORTS_TOKEN")
        if required_tokens:
            raise EnvironmentError(
                "Missing required API token(s); no backfill was started: "
                + ", ".join(required_tokens)
            )

        errors = 0
        for code, code_events in sorted(grouped.items()):
            start, end = _event_date_range(code_events)
            try:
                stored = _sync_competition(conn, code, start, end)
            except Exception as exc:
                print(
                    f"ERROR {code} ({start} to {end}): {exc}",
                    file=sys.stderr,
                )
                errors += 1
                continue

            linked = unmatched = 0
            for row in code_events:
                event = Event(
                    event_id=row["event_id"],
                    event_name=row["event_name"],
                    start_time=row["start_time"],
                    tournament_name=row["tournament_name"],
                )
                if link_nt_event_to_fd_match(
                    conn, event, competition_code=code
                ):
                    linked += 1
                else:
                    unmatched += 1

            print(
                f"  {code}: stored {stored}, linked {linked}, "
                f"still unmatched {unmatched}"
            )

        if errors:
            raise RuntimeError(
                f"Backfill finished with {errors} provider error(s); "
                "successful competitions are saved and can be rerun safely."
            )


if __name__ == "__main__":
    main()
