"""
CLI: Run backtest for a date range.

Evaluates saved dutching findings against actual match results fetched from
football-data.org. Run sync_results.py first to refresh match statuses.

Usage
-----
    # After running sync_results with --status FINISHED for the same dates:
    python scripts/backtest.py --date 2026-03-07 --db dutching.db
    python scripts/backtest.py --date-from 2026-03-01 --date-to 2026-03-31 --db dutching.db
    python scripts/backtest.py --date 2026-03-07 --market OU --db dutching.db --verbose
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# Force UTF-8 output on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from db import db_connection, init_db
from backtest import run_backtest, BacktestRow, BacktestSummary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backtest dutching findings against actual results"
    )
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        help="Single date to backtest",
    )
    grp.add_argument(
        "--date-from",
        metavar="YYYY-MM-DD",
        help="Start of date range",
    )
    parser.add_argument(
        "--date-to",
        metavar="YYYY-MM-DD",
        help="End of date range (used with --date-from)",
    )
    parser.add_argument(
        "--market",
        metavar="TYPE",
        help="Filter by market type: OU, BTTS, RESULT_OU",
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
        help="Print per-finding detail table",
    )
    return parser.parse_args()


def _fmt_pct(v: float) -> str:
    return f"{v*100:+.1f}%"


def _print_summary(summary: BacktestSummary) -> None:
    print(f"\n{'─'*56}")
    print(f"  Findings total       : {summary.total}")
    print(f"  Linked + FINISHED    : {summary.evaluable + summary.unknowns}")
    print(f"    - evaluable        : {summary.evaluable}")
    print(f"    - unknown outcome  : {summary.unknowns}")
    print(f"  Not finished yet     : {summary.not_finished}")

    if summary.evaluable == 0:
        print("\n  No FINISHED matches yet — run sync_results.py after games are played.")
        print(f"{'─'*56}\n")
        return

    print(f"\n  Hit rate             : {summary.wins}/{summary.evaluable} "
          f"({summary.hit_rate*100:.1f}%)")
    print(f"  Mean edge            : {_fmt_pct(summary.mean_edge)}")
    print(f"  Theoretical ROI/bet  : {_fmt_pct(summary.theoretical_roi)}")
    print(f"  Actual ROI/bet       : {_fmt_pct(summary.actual_roi)}")

    if summary.by_market:
        print(f"\n  {'Market':<14} {'N':>4} {'Wins':>5} {'Hit%':>6} {'ROI/bet':>9}")
        print(f"  {'─'*14} {'─'*4} {'─'*5} {'─'*6} {'─'*9}")
        for mkt, d in sorted(summary.by_market.items()):
            n = d["total"]
            w = d["wins"]
            roi = d["roi"] / n if n > 0 else 0.0
            hit = w / n if n > 0 else 0.0
            print(f"  {mkt:<14} {n:>4} {w:>5} {hit*100:>5.1f}% {_fmt_pct(roi):>9}")

    print(f"{'─'*56}\n")


def _print_detail(rows: list[BacktestRow]) -> None:
    print(f"\n  {'Event':<34} {'Target':<22} {'Odds':>5} {'Edge':>6} "
          f"{'Score':>6} {'W':>3}")
    print(f"  {'─'*34} {'─'*22} {'─'*5} {'─'*6} {'─'*6} {'─'*3}")
    for r in rows:
        if r.won is None:
            w_str = "?" if r.status == "FINISHED" else "-"
        else:
            w_str = "Y" if r.won else "N"

        score = (f"{r.actual_home}-{r.actual_away}"
                 if r.status == "FINISHED" and r.actual_home >= 0
                 else r.status[:6])

        sel = r.target_selection_name[:22]
        evt = r.event_name[:34]

        print(f"  {evt:<34} {sel:<22} {r.target_odds:>5.2f} "
              f"{r.edge*100:>5.1f}% {score:>6} {w_str:>3}")


def main() -> None:
    args = parse_args()

    date_from = args.date or args.date_from
    date_to   = args.date or args.date_to or date_from

    with db_connection(args.db) as conn:
        init_db(conn)
        rows, summary = run_backtest(
            conn,
            date_from=date_from,
            date_to=date_to,
            market_type=args.market,
        )

    label = date_from if date_from == date_to else f"{date_from} – {date_to}"
    mkt_label = f" [{args.market}]" if args.market else ""
    print(f"\nBacktest: {label}{mkt_label}")

    if not rows:
        print("  No findings with FD match links found for this period.")
        return

    if args.verbose:
        _print_detail(rows)

    _print_summary(summary)


if __name__ == "__main__":
    main()
