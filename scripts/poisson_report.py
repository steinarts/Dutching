"""
Reporting script: Market-implied goal expectations from saved Poisson fits.

Reads from the SQLite database written by poisson_analyze.py and shows
three leaderboards based on the most recent fit per event:

  1. Highest market_implied_goals (lambda_total) — high-scoring games
  2. Lowest  market_implied_goals (lambda_total) — low-scoring / defensive games
  3. Biggest home/away imbalance (|lambda_home - lambda_away|)

Usage
-----
    python scripts/poisson_report.py
    python scripts/poisson_report.py --date 2026-03-06
    python scripts/poisson_report.py --db path/to/poisson_fits.db --top 10
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# Force UTF-8 output on Windows.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from odds_market_analyzer.poisson_db import DEFAULT_DB


# ── helpers ───────────────────────────────────────────────────────────────────

def _fetch_latest_fits(db_path: Path, date_filter: str | None) -> list[dict]:
    """Return the most recent fit per event, optionally filtered by start_time date."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        if date_filter:
            rows = conn.execute(
                """
                SELECT
                    event_id, event_name, start_time,
                    lambda_home, lambda_away, lambda_total, loss,
                    MAX(fetched_at) AS fetched_at
                FROM poisson_fits
                WHERE start_time LIKE ?
                GROUP BY event_id
                ORDER BY lambda_total DESC
                """,
                (f"{date_filter}%",),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT
                    event_id, event_name, start_time,
                    lambda_home, lambda_away, lambda_total, loss,
                    MAX(fetched_at) AS fetched_at
                FROM poisson_fits
                GROUP BY event_id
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
        metavar="PATH",
        default=str(DEFAULT_DB),
        help=f"SQLite database to read from (default: {DEFAULT_DB})",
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
    db_path = Path(args.db)

    if not db_path.exists():
        sys.exit(f"Database not found: {db_path}\nRun poisson_analyze.py first.")

    rows = _fetch_latest_fits(db_path, date_filter=args.date)
    if not rows:
        label = f" for {args.date}" if args.date else ""
        print(f"No fits found{label} in {db_path}.")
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
