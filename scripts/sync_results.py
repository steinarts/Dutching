"""
CLI: Batch-prefetch football-data.org match results for a competition/period.

Fetches matches and upserts them into the local SQLite cache (fd_matches table).

Usage
-----
    python scripts/sync_results.py \\
        --competition PL \\
        --date-from 2026-03-01 \\
        --date-to   2026-03-31 \\
        --status    FINISHED \\
        --db        dutching.db

    # Multiple competitions in one call:
    python scripts/sync_results.py \\
        --competition PL SA FL1 NES \\
        --date-from 2026-03-01 \\
        --date-to   2026-03-31 \\
        --status    FINISHED \\
        --db        dutching.db

Environment
-----------
    FOOTBALL_DATA_TOKEN   — required for FD competitions (PL, SA, FL1, etc.)
    API_SPORTS_TOKEN      — required for API-Sports competitions (NES)
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Allow importing project-level modules when called as a script
sys.path.insert(0, str(Path(__file__).parent.parent))

# Force UTF-8 output on Windows to handle Norwegian characters
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from db import db_connection, init_db
from football_data_api import get_matches
from results_cache import upsert_matches, upsert_normalized_rows
from results.api_sports_provider import (
    COMPETITION_LEAGUE_MAP as _API_SPORTS_MAP,
    FD_COMPETITION_CODES as _FD_CODES,
    get_competition_fixtures,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync football match results to local SQLite cache"
    )
    parser.add_argument(
        "--competition",
        nargs="+",
        metavar="CODE",
        required=True,
        help='Competition code(s), e.g. PL SA FL1 BL1 PD CL NES',
    )
    parser.add_argument(
        "--date-from",
        metavar="YYYY-MM-DD",
        help="Start of date range (inclusive)",
    )
    parser.add_argument(
        "--date-to",
        metavar="YYYY-MM-DD",
        help="End of date range (inclusive)",
    )
    parser.add_argument(
        "--status",
        metavar="STATUS",
        help="Filter by match status: FINISHED, SCHEDULED, LIVE, etc. (FD only)",
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        default="dutching.db",
        help="Path to SQLite database (default: dutching.db)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    log = logging.getLogger(__name__)

    total = 0
    errors = 0

    with db_connection(args.db) as conn:
        init_db(conn)

        for code in args.competition:
            print(f"Fetching {code} [{args.date_from} ... {args.date_to}] ...")
            try:
                if code in _FD_CODES:
                    # football-data.org
                    matches = get_matches(
                        competition_code=code,
                        date_from=args.date_from,
                        date_to=args.date_to,
                        status=args.status,
                    )
                    n = upsert_matches(conn, code, matches)
                elif code in _API_SPORTS_MAP:
                    # API-Sports / API-Football (NES, BL2, EL1, EL2, ...)
                    rows = get_competition_fixtures(
                        competition_code=code,
                        date_from=args.date_from,
                        date_to=args.date_to,
                    )
                    n = upsert_normalized_rows(conn, rows)
                else:
                    log.error(
                        "Unknown competition code %r -- add to FD_COMPETITION_CODES "
                        "or COMPETITION_LEAGUE_MAP in api_sports_provider.py", code
                    )
                    errors += 1
                    continue

                print(f"  {code}: {n} match(es) upserted.")
                total += n
            except Exception as exc:
                log.error("Failed for competition %s: %s", code, exc)
                errors += 1

    print(f"\nDone. {total} total match(es) upserted to {args.db}.")
    if errors:
        print(f"WARNING: {errors} competition(s) failed -- see log above.")
        sys.exit(1)


if __name__ == "__main__":
    main()
