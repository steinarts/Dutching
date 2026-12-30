"""
Reporting script: Market-implied goal expectations from saved Poisson fits.

Reads Poisson fit rows in PostgreSQL written by poisson_analyze.py and shows
three leaderboards based on the most recent fit per event:

  1. Highest market_implied_goals (lambda_total) — high-scoring games
  2. Lowest  market_implied_goals (lambda_total) — low-scoring / defensive games
  3. Biggest home/away imbalance (|lambda_home - lambda_away|)

Usage
-----
    python scripts/poisson_report.py
    python scripts/poisson_report.py --date 2026-03-06
    python scripts/poisson_report.py --top 10
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# Force UTF-8 output on Windows.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from db import db_connection


# ── helpers ───────────────────────────────────────────────────────────────────

def _fetch_latest_fits(database_url: str | None, date_filter: str | None) -> list[dict]:
    """Return the most recent fit per event, optionally filtered by start_time date."""
    with db_connection(database_url) as conn:
        if date_filter:
            rows = conn.execute(
                """
                SELECT
                    event_id, event_name, start_time,
                    lambda_home, lambda_away, lambda_total, loss, fetched_at
                FROM (
                    SELECT DISTINCT ON (event_id)
                        event_id, event_name, start_time,
                        lambda_home, lambda_away, lambda_total, loss, fetched_at
                    FROM poisson_fits
                    WHERE start_time LIKE ?
                    ORDER BY event_id, fetched_at DESC
                ) latest
                ORDER BY lambda_total DESC
                """,
                (f"{date_filter}%",),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT
                    event_id, event_name, start_time,
                    lambda_home, lambda_away, lambda_total, loss, fetched_at
                FROM (
                    SELECT DISTINCT ON (event_id)
                        event_id, event_name, start_time,
                        lambda_home, lambda_away, lambda_total, loss, fetched_at
                    FROM poisson_fits
                    ORDER BY event_id, fetched_at DESC
                ) latest
                ORDER BY lambda_total DESC
                """,
            ).fetchall()
    return [dict(r) for r in rows]


def _print_table(
    rows: list[dict],
    *,
    sort_key: str,
    reverse: bool,
    top: int,
    title: str,
) -> None:
    sorted_rows = sorted(rows, key=lambda r: r[sort_key], reverse=reverse)[:top]
    print(f"\n{title}")
    print(f"  {'Match':<35} {'Home':>5}  {'Away':>5}  {'Total':>5}  {'Loss':>8}")
    print(f"  {'─'*35} {'─'*5}  {'─'*5}  {'─'*5}  {'─'*8}")
    for r in sorted_rows:
        diff = r["lambda_home"] - r["lambda_away"]
        print(
            f"  {r['event_name']:<35}"
            f" {r['lambda_home']:>5.2f}"
            f"  {r['lambda_away']:>5.2f}"
            f"  {r['lambda_total']:>5.2f}"
            f"  {r['loss']:>8.5f}"
        )


def _print_imbalance_table(rows: list[dict], top: int) -> None:
    """Show biggest |lambda_home - lambda_away| differences."""
    scored = sorted(rows, key=lambda r: abs(r["lambda_home"] - r["lambda_away"]), reverse=True)[:top]
    print(f"\nBiggest home/away imbalance  (|home - away|)")
    print(f"  {'Match':<35} {'Home':>5}  {'Away':>5}  {'Diff':>6}  {'Favours'}")
    print(f"  {'─'*35} {'─'*5}  {'─'*5}  {'─'*6}  {'─'*7}")
    for r in scored:
        diff = r["lambda_home"] - r["lambda_away"]
        favours = "Home" if diff > 0 else "Away"
        print(
            f"  {r['event_name']:<35}"
            f" {r['lambda_home']:>5.2f}"
            f"  {r['lambda_away']:>5.2f}"
            f"  {abs(diff):>6.2f}"
            f"  {favours}"
        )


# ── argument parsing ──────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Report market-implied goal expectations from saved Poisson fits"
    )
    parser.add_argument(
        "--db",
        metavar="URL",
        help="PostgreSQL connection URL (default: DATABASE_URL)",
    )
    parser.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        help="Filter by match start_time date (e.g. 2026-03-06)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=5,
        metavar="N",
        help="Number of rows per leaderboard (default: 5)",
    )
    return parser.parse_args()


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    args = parse_args()
    rows = _fetch_latest_fits(args.db, date_filter=args.date)
    if not rows:
        label = f" for {args.date}" if args.date else ""
        print(f"No fits found{label} in PostgreSQL.")
        return

    date_label = f" — {args.date}" if args.date else ""
    print(f"\nPoisson fit report{date_label}  ({len(rows)} events)")
    print(f"market_implied_goals — NOT shot-based xG; derived from bookmaker odds")

    _print_table(
        rows,
        sort_key="lambda_total",
        reverse=True,
        top=args.top,
        title=f"Highest market_implied_goals (top {args.top})",
    )
    _print_table(
        rows,
        sort_key="lambda_total",
        reverse=False,
        top=args.top,
        title=f"Lowest market_implied_goals (top {args.top})",
    )
    _print_imbalance_table(rows, top=args.top)


if __name__ == "__main__":
    main()
