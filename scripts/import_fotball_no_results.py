"""Import Norwegian match results from manually downloaded Fotball.no exports.

The command is a dry run unless --execute is supplied. Provide one --file for
each tournament export to import.

    python scripts/import_fotball_no_results.py --file C:\\Downloads\\Eliteserien.xlsx
    python scripts/import_fotball_no_results.py --file C:\\Downloads\\Eliteserien.xlsx --execute
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from db import db_connection, init_db
from match_results import link_nt_event_to_fd_match
from models import Event
from results.fotball_no_provider import (
    competition_code_for_tournament,
    parse_calendar_xlsx,
)
from results_cache import upsert_normalized_rows
from scripts.backfill_results import _unresolved_events


def _normalize_competition_name(name: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", name.casefold()))


def _same_competition(source_name: str, event_name: str) -> bool:
    source = _normalize_competition_name(source_name)
    event = _normalize_competition_name(event_name)
    event = re.sub(r"^(?:norge|norway)\s+", "", event)
    if source == event:
        return bool(source)
    return bool(
        len(source) >= 6
        and len(event) >= 6
        and (source in event or event in source)
    )


def _has_home_away(event_name: str) -> bool:
    teams = event_name.split(" - ", 1)
    return len(teams) == 2 and all(team.strip() for team in teams)


def _tournament_for_event(event, tournament_date_ranges):
    event_date = event["start_time"][:10]
    for tournament, (date_from, date_to) in tournament_date_ranges.items():
        within_tournament_dates = date_from <= event_date <= date_to
        same_competition = _same_competition(
            tournament,
            event["tournament_name"],
        )
        if within_tournament_dates and same_competition:
            return tournament
    return None


def _load_matches(file_paths: list[str]) -> list[dict]:
    fetched_at = datetime.now(timezone.utc).isoformat()
    matches_by_id = {}
    for file_path in file_paths:
        matches = parse_calendar_xlsx(
            Path(file_path).read_bytes(),
            fetched_at=fetched_at,
        )
        for match in matches:
            previous = matches_by_id.get(match["fd_match_id"])
            if previous is not None:
                result_fields = (
                    "utc_date", "home_name", "away_name",
                    "home_goals", "away_goals",
                )
                if any(
                    previous[field] != match[field]
                    for field in result_fields
                ):
                    raise ValueError(
                        "Conflicting Fotball.no rows for match ID "
                        f"{match['fd_match_id']}."
                    )
                continue
            matches_by_id[match["fd_match_id"]] = match
    return list(matches_by_id.values())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Import Norwegian match results from downloaded Fotball.no "
            "Excel exports."
        )
    )
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        required=True,
        metavar="PATH",
        help="Path to an Excel export; repeat for additional tournaments.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Store results and link them to unresolved events.",
    )
    parser.add_argument(
        "--db",
        metavar="URL",
        help="PostgreSQL connection URL (default: DATABASE_URL)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    matches = _load_matches(args.files)
    if not matches:
        print("The supplied files contain no completed match results.")
        return

    date_from = min(match["utc_date"][:10] for match in matches)
    date_to = max(match["utc_date"][:10] for match in matches)
    tournament_date_ranges = {}
    for match in matches:
        tournament = match["tournament_name"]
        match_date = match["utc_date"][:10]
        current_range = tournament_date_ranges.get(tournament)
        if current_range is None:
            tournament_date_ranges[tournament] = (match_date, match_date)
        else:
            tournament_date_ranges[tournament] = (
                min(current_range[0], match_date),
                max(current_range[1], match_date),
            )

    with db_connection(args.db) as conn:
        init_db(conn)
        events = []
        for event in _unresolved_events(conn, date_from, date_to):
            if not _has_home_away(event["event_name"]):
                continue
            tournament = _tournament_for_event(
                event,
                tournament_date_ranges,
            )
            if tournament is not None:
                events.append((event, tournament))

        print(
            f"Fotball.no import: {len(matches)} completed match(es), "
            f"{len(events)} unresolved event(s), "
            f"{len(tournament_date_ranges)} tournament(s) "
            f"[{date_from} ... {date_to}]"
        )
        if not args.execute:
            print("Dry run only. Add --execute to store and link results.")
            return

        stored = upsert_normalized_rows(conn, matches)
        linked = 0
        unmatched = 0
        for row, tournament in events:
            event = Event(
                event_id=row["event_id"],
                event_name=row["event_name"],
                start_time=row["start_time"],
                tournament_name=row["tournament_name"],
            )
            result = link_nt_event_to_fd_match(
                conn,
                event,
                competition_code=competition_code_for_tournament(
                    tournament
                ),
                provider="fotball.no",
            )
            if result:
                linked += 1
            else:
                unmatched += 1

        print(
            f"Done. stored={stored}  linked={linked}  unmatched={unmatched}"
        )


if __name__ == "__main__":
    main()
