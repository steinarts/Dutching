"""
CLI: Poisson goal-model value analysis for NT football events.

Fits a pure Poisson model (lambda_home, lambda_away) to each event's market
odds via grid search, then reports selections where the bookmaker's odds
imply more value than the model's fair price.

Usage
-----
    python scripts/poisson_analyze.py
    python scripts/poisson_analyze.py --date 2026-03-10
    python scripts/poisson_analyze.py --date 2026-03-10 --min-edge 0.05
    python scripts/poisson_analyze.py --verbose
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, date, timezone
from pathlib import Path

# Allow importing project-level modules when called as a script.
sys.path.insert(0, str(Path(__file__).parent.parent))

# Force UTF-8 output on Windows for Norwegian market/team names.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import sqlite3

import pytz

from db import db_connection, init_db as init_dutching_db, save_model_prediction, save_value_bet
from models import Event, Market, Selection
from odds_market_analyzer.match_fingerprint import build_fingerprint, print_fingerprint_summary
from odds_market_analyzer.poisson_db import DEFAULT_DB, init_db, save_fit, save_fingerprint
from odds_market_analyzer.value_analysis import analyze_event_value, get_skip_reason

OSLO_TZ = pytz.timezone("Europe/Oslo")

_DEFAULT_LOG = Path(__file__).parent.parent / "logs" / "poisson_analyze.log"


# ── argument parsing ──────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Poisson value analysis for Norsk Tipping football odds"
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
        default=0.50,
        metavar="FLOAT",
        help="Maximum edge to save/report (default: 0.50 = 50%%). Findings above"
             " this threshold typically reflect thin markets with unreliable pricing.",
    )
    parser.add_argument(
        "--step",
        type=float,
        default=0.05,
        metavar="FLOAT",
        help="Lambda grid step for fitting (default: 0.05)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        default=str(DEFAULT_DB),
        help=f"SQLite database for saving fits (default: {DEFAULT_DB})",
    )
    parser.add_argument(
        "--dc-cs",
        action="store_true",
        help="Use Dixon-Coles adjusted matrix for correct-score scan (default: Poisson)",
    )
    _default_dutching_db = str(Path(__file__).parent.parent / "dutching.db")
    parser.add_argument(
        "--dutching-db",
        metavar="PATH",
        default=_default_dutching_db,
        help=f"SQLite database for odds_history and model_predictions (default: {_default_dutching_db})",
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


def _write_log(log_path: str, line: str) -> None:
    """Append one timestamped line to the log file, creating parent dirs if needed."""
    p = Path(log_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with p.open("a", encoding="utf-8") as f:
        f.write(f"{ts}  {line}\n")


def load_events_from_db(db_path: str, for_date: date) -> list[Event]:
    """Load events, markets, and selections for *for_date* from the local SQLite DB.

    Events are matched by the ISO date prefix of their ``start_time`` column
    (e.g. ``2026-03-08``).  Market type keys are read directly from the DB —
    they were written there by ``sync_nt_odds.py`` after classification.
    """
    date_prefix = for_date.isoformat()  # "YYYY-MM-DD"
    with db_connection(db_path) as conn:
        conn.row_factory = sqlite3.Row

        erows = conn.execute(
            "SELECT event_id, event_name, start_time FROM events WHERE start_time LIKE ?",
            (f"{date_prefix}%",),
        ).fetchall()

        events: list[Event] = []
        for erow in erows:
            event = Event(
                event_id=erow["event_id"],
                event_name=erow["event_name"],
                start_time=erow["start_time"],
            )

            mrows = conn.execute(
                "SELECT market_id, event_id, market_name, market_type_key"
                " FROM markets WHERE event_id = ?",
                (event.event_id,),
            ).fetchall()

            for mrow in mrows:
                market = Market(
                    market_id=mrow["market_id"],
                    event_id=mrow["event_id"],
                    market_name=mrow["market_name"],
                    market_type_key=mrow["market_type_key"],
                )

                srows = conn.execute(
                    "SELECT selection_id, selection_name, selection_value, odds_raw"
                    " FROM selections WHERE market_id = ?",
                    (market.market_id,),
                ).fetchall()

                for srow in srows:
                    market.selections.append(
                        Selection(
                            selection_id=srow["selection_id"],
                            selection_name=srow["selection_name"],
                            selection_short_name="",
                            selection_value=srow["selection_value"],
                            _odds_raw=srow["odds_raw"],
                        )
                    )

                event.markets.append(market)

            events.append(event)

    return events


# ── output formatting ─────────────────────────────────────────────────────────

_MARKET_LABELS = {
    "home":     "Home win",
    "draw":     "Draw    ",
    "away":     "Away win",
    "over25":   "Over 2.5",
    "under25":  "Under2.5",
    "btts_yes": "BTTS Yes",
    "btts_no":  "BTTS No ",
}


def _market_type_from_name(market_name: str) -> str:
    """Derive a normalised market-type tag from the raw NT market name."""
    n = market_name.lower()
    if "over" in n or "under" in n:
        return "OU"
    if "begge lag" in n or "btts" in n or "both team" in n:
        return "BTTS"
    return "1X2"

def _print_event_header(
    loss: float,
    dc_loss: float,
    dc_rho: float,
    market_probs: dict,
    model_probs: dict,
    fit_mode: str,
    loss_1x2: float,
    loss_ou: float,
    loss_btts: float,
    loss_penalty: float,
) -> None:
    print(f"  fit_mode: {fit_mode}")
    print(
        f"  loss  Poisson={loss:.5f}  DC(rho={dc_rho:+.2f})={dc_loss:.5f}"
        + ("  [DC better]" if dc_loss < loss else "  [Poisson better]")
    )
    print(
        f"  components: 1X2={loss_1x2:.5f}"
        f"  OU={loss_ou:.5f}"
        f"  BTTS={loss_btts:.5f}"
        f"  penalty={loss_penalty:.5f}"
    )

    # Market vs model table — only show rows present in market_probs.
    print(f"\n  {'Market':<10} {'Bookie':>7}  {'Model':>7}")
    print(f"  {'─'*10} {'─'*7}  {'─'*7}")
    for key, label in _MARKET_LABELS.items():
        if key not in market_probs:
            continue
        mp = market_probs[key]
        mo = model_probs.get(key, 0.0)
        print(f"  {label} {mp:>7.4f}  {mo:>7.4f}")


def _print_dc_comparison(
    market_probs: dict,
    model_probs: dict,
    dc_model_probs: dict,
    dc_rho: float,
    dc_top_scores: list,
) -> None:
    """Print a 3-column Poisson vs DC comparison table."""
    print(f"\n  Poisson vs Dixon-Coles (rho={dc_rho:+.2f})")
    print(f"  {'Market':<10} {'Bookie':>7}  {'Poisson':>7}  {'DC':>7}  {'Δ':>7}")
    print(f"  {'─'*10} {'─'*7}  {'─'*7}  {'─'*7}  {'─'*7}")
    for key, label in _MARKET_LABELS.items():
        if key not in market_probs:
            continue
        bk = market_probs[key]
        po = model_probs.get(key, 0.0)
        dc = dc_model_probs.get(key, 0.0)
        delta = dc - po
        print(f"  {label} {bk:>7.4f}  {po:>7.4f}  {dc:>7.4f}  {delta:>+7.4f}")
    if dc_top_scores:
        print(f"\n  Top DC scores")
        for home, away, prob in dc_top_scores:
            print(f"    {home}-{away}  {prob * 100:.1f}%")


def _print_btts_dc_analysis(result: dict) -> None:
    """Print BTTS Yes/No analysis derived from the DC matrix."""
    btts = result.get("btts_dc_analysis")
    if btts is None:
        # BTTS market not available — show model probs only (no bookie comparison).
        yes_p = result.get("btts_dc_yes_prob", 0.0)
        no_p  = result.get("btts_dc_no_prob", 0.0)
        print(f"\n  BTTS analysis (from DC matrix — no market odds)")
        print(f"  {'':10} {'Prob':>7}  {'Fair':>6}")
        print(f"  {'─'*10} {'─'*7}  {'─'*6}")
        print(f"  {'Yes':<10} {yes_p * 100:>6.1f}%  {1.0/yes_p:>6.2f}" if yes_p > 0 else "  Yes        n/a")
        print(f"  {'No':<10} {no_p  * 100:>6.1f}%  {1.0/no_p:>6.2f}"  if no_p  > 0 else "  No         n/a")
        return

    print(f"\n  BTTS analysis (from DC matrix)")
    print(f"  {'':10} {'Prob':>7}  {'Fair':>6}  {'Bookie':>6}  {'Edge':>7}")
    print(f"  {'─'*10} {'─'*7}  {'─'*6}  {'─'*6}  {'─'*7}")
    for label, side in (("Yes", btts["yes"]), ("No", btts["no"])):
        prob   = side["model_prob"]
        fo     = side["fair_odds"]
        bk     = side["bookie_odds"]
        edge   = side["edge"]
        bk_str   = f"{bk:>6.2f}" if bk else "    --"
        edge_str = f"{edge * 100:>+6.1f}%" if edge is not None else "    --"
        print(f"  {label:<10} {prob * 100:>6.1f}%  {fo:>6.2f}  {bk_str}  {edge_str}")


def _print_combo_analysis(result: dict) -> None:
    """Print combo market model probabilities derived from the DC matrix."""
    combos = result.get("combo_analysis")
    if not combos:
        return

    _COMBO_LABELS = [
        ("away_win_and_btts",   "Away win + BTTS  "),
        ("away_win_and_over25", "Away win + O2.5  "),
        ("home_win_and_btts",   "Home win + BTTS  "),
        ("home_win_and_over25", "Home win + O2.5  "),
    ]

    print(f"\n  Combo probabilities (DC matrix)")
    print(f"  {'Market':<20} {'Prob':>7}  {'Fair':>6}  {'Bookie':>6}  {'Edge':>7}")
    print(f"  {'─'*20} {'─'*7}  {'─'*6}  {'─'*6}  {'─'*7}")
    for key, label in _COMBO_LABELS:
        entry = combos.get(key)
        if entry is None:
            continue
        prob = entry["model_prob"]
        fo   = entry["fair_odds"]
        bk   = entry["bookie_odds"]
        edge = entry["edge"]
        bk_str   = f"{bk:>6.2f}" if bk else "    --"
        edge_str = f"{edge * 100:>+6.1f}%" if edge is not None else "    --"
        print(f"  {label:<20} {prob * 100:>6.1f}%  {fo:>6.2f}  {bk_str}  {edge_str}")


def _print_cs_scan(cs_scan: list[dict]) -> None:
    """Print the CS market scan table (positive-edge selections only, diagnostics)."""
    positive = [row for row in cs_scan if row["edge"] >= 0]
    if not positive:
        return
    print(f"\n  CS scan (all positive-edge)")
    print(f"  {'Score':<20} {'Prob':>6}  {'Fair':>6}  {'Bookie':>6}  {'Edge':>7}")
    print(f"  {'─'*20} {'─'*6}  {'─'*6}  {'─'*6}  {'─'*7}")
    for row in positive:
        print(
            f"  {row['selection_name']:<20}"
            f" {row['model_prob'] * 100:>5.1f}%"
            f"  {row['fair_odds']:>6.2f}"
            f"  {row['bookmaker_odds']:>6.2f}"
            f"  {row['edge'] * 100:>+6.1f}%"
        )


def _print_cs_findings(cs_findings: list[dict]) -> None:
    """Print actionable CS value bets (filtered, ranked by prob*EV score)."""
    if not cs_findings:
        return
    print(f"\n  CS value bets (prob>=5%, fair<=25, bookie<=50, edge 0-200%)")
    print(f"  {'Score':<20} {'Prob':>6}  {'Fair':>6}  {'Bookie':>6}  {'Edge':>7}  {'EV':>7}  {'Score*':>7}")
    print(f"  {'─'*20} {'─'*6}  {'─'*6}  {'─'*6}  {'─'*7}  {'─'*7}  {'─'*7}")
    for row in cs_findings:
        ev = row["bookmaker_odds"] * row["model_prob"] - 1
        score = row["model_prob"] * ev
        print(
            f"  {row['selection_name']:<20}"
            f" {row['model_prob'] * 100:>5.1f}%"
            f"  {row['fair_odds']:>6.2f}"
            f"  {row['bookmaker_odds']:>6.2f}"
            f"  {row['edge'] * 100:>+6.1f}%"
            f"  {ev * 100:>+6.1f}%"
            f"  {score * 100:>+6.2f}%"
        )
    print(f"  * Score = prob × EV  (ranking key)")


def _print_findings(findings: list[dict]) -> None:
    if not findings:
        return

    from odds_market_analyzer.bet_classifier import ACTIONABLE, WATCHLIST

    actionable = [f for f in findings if f.get("classification") in ACTIONABLE]
    watchlist  = [f for f in findings if f.get("classification") == WATCHLIST]

    def _fmt_finding(i: int, f: dict, label_suffix: str = "") -> None:
        cls   = f.get("classification", "")
        score = f.get("bet_score", 0.0)
        h_lbl = f.get("heuristic_label", "")
        h_line = f"\n       heuristic  : {h_lbl}" if h_lbl and not h_lbl.endswith("_PASS") else ""
        print(
            f"  {i}) [{cls}]{label_suffix} {f['market_name']} — {f['selection_name']}\n"
            f"       model prob : {f['model_prob']:.4f}\n"
            f"       fair odds  : {f['fair_odds']:.2f}\n"
            f"       bookie odds: {f['bookmaker_odds']:.2f}\n"
            f"       edge       : {f['edge'] * 100:+.1f}%\n"
            f"       bet score  : {score * 100:+.3f}%"
            + h_line
        )

    if actionable:
        sorted_act = sorted(actionable, key=lambda x: x.get("bet_score", 0), reverse=True)
        print(f"\n  Value bets (actionable — {len(actionable)}):")
        for i, f in enumerate(sorted_act, 1):
            _fmt_finding(i, f)

    if watchlist:
        sorted_wl = sorted(watchlist, key=lambda x: x.get("bet_score", 0), reverse=True)
        print(f"\n  Watchlist (lower confidence — {len(watchlist)}):")
        for i, f in enumerate(sorted_wl, 1):
            _fmt_finding(i, f, " [WATCHLIST]")


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    args = parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )

    for_date = resolve_date(args.date)
    print(f"\nPoisson analysis — {for_date.isoformat()}")
    print(f"Loading Norsk Tipping FBL events from {args.dutching_db} ...")

    events = load_events_from_db(args.dutching_db, for_date)
    if not events:
        print("No events found for this date. Run sync_nt_odds.py first.")
        _write_log(args.log_file, f"WARN  date={for_date}  no events found in DB")
        return

    print(f"Analysing {len(events)} event(s) (edge: {args.min_edge * 100:.0f}%–{args.max_edge * 100:.0f}%) ...")

    db_path = Path(args.db)
    init_db(db_path)

    # Ensure dutching.db contains the backtesting tables (created if absent).
    with db_connection(args.dutching_db) as dutching_conn:
        init_dutching_db(dutching_conn)

    total_standard_findings = 0
    total_actionable = 0
    total_watchlist = 0
    total_cs_findings = 0
    skipped: list[tuple[str, str]] = []  # (event_name, reason)
    no_value = 0

    for event in events:
        result = analyze_event_value(
            event,
            event.markets,
            min_edge=args.min_edge,
            step=args.step,
        )

        if result is None:
            reason = get_skip_reason(event.markets) or "unknown"
            skipped.append((event.event_name, reason))
            continue

        findings = result["findings"]
        # Select Poisson or DC correct-score scan based on --dc-cs flag.
        cs_scan     = result["dc_cs_scan"]     if args.dc_cs else result["cs_scan"]
        cs_findings = result["dc_cs_findings"] if args.dc_cs else result["cs_findings"]

        # Use the same timestamp for both tables so rows are linked.
        fetched_at = datetime.now(timezone.utc).isoformat()

        save_fit(
            event_id=event.event_id,
            event_name=event.event_name,
            start_time=event.start_time,
            lambda_home=result["lambda_home"],
            lambda_away=result["lambda_away"],
            loss=result["fit_loss"],
            db_path=db_path,
            fetched_at=fetched_at,
        )
        save_fingerprint(
            event_id=event.event_id,
            event_name=event.event_name,
            start_time=event.start_time,
            result=result,
            db_path=db_path,
            fetched_at=fetched_at,
        )

        # Build and print the match fingerprint (entropy, outcome probs, dominance, volatility).
        fp = build_fingerprint(
            event.event_id,
            event.event_name,
            result["lambda_home"],
            result["lambda_away"],
            result["matrix"],
            result["dc_matrix"],
            lambda *args: None,  # no bookie CS lookup here
        )
        print_fingerprint_summary(fp)

        # Persist model prediction to dutching.db for backtesting.
        with db_connection(args.dutching_db) as dutching_conn:
            save_model_prediction(
                dutching_conn,
                event_id=event.event_id,
                model_version="poisson_dc_v1",
                lambda_home=fp["lambda_home"],
                lambda_away=fp["lambda_away"],
                home_win_prob=fp["home_win_prob"],
                draw_prob=fp["draw_prob"],
                away_win_prob=fp["away_win_prob"],
                entropy=fp["entropy"],
                dominance_index=fp["dominance_index"],
                goal_volatility=fp["goal_volatility"],
            )
            # Persist all value findings (standard + CS) to value_bets.
            # Skip findings outside the edge window — high edge usually means
            # the model lacks sufficient data on one of the teams.
            for f in findings:
                if f["edge"] > args.max_edge:
                    logging.info(
                        "Skipping value_bet edge=%.1f%% > max=%.0f%%: %s %s",
                        f["edge"] * 100, args.max_edge * 100,
                        event.event_name, f["selection_name"],
                    )
                    continue
                save_value_bet(
                    dutching_conn,
                    event_id=event.event_id,
                    event_name=event.event_name,
                    market_name=f["market_name"],
                    market_type=_market_type_from_name(f["market_name"]),
                    selection_name=f["selection_name"],
                    odds=f["bookmaker_odds"],
                    bookie_prob=1.0 / f["bookmaker_odds"] if f["bookmaker_odds"] else 0.0,
                    model_prob=f["model_prob"],
                    fair_odds=f["fair_odds"],
                    edge=f["edge"],
                    lambda_home=result["lambda_home"],
                    lambda_away=result["lambda_away"],
                    model_version="poisson_dc_v1",
                    analysis_time=fetched_at,
                    classification=f.get("classification", ""),
                    bet_score=f.get("bet_score", 0.0),
                    loss_dc=result.get("dc_fit_loss"),
                    entropy=result.get("entropy_dc"),
                )
            for f in cs_findings:
                from odds_market_analyzer.bet_classifier import (
                    classify_bet_realistic as _classify,
                    bet_score as _bs,
                )
                cs_cls = _classify(
                    market_type="CS",
                    edge=f["edge"],
                    model_prob=f["model_prob"],
                    odds=f["bookmaker_odds"],
                    loss_dc=result.get("dc_fit_loss"),
                    entropy=result.get("entropy_dc"),
                )
                is_12 = f["selection_name"] == "1-2"
                save_value_bet(
                    dutching_conn,
                    event_id=event.event_id,
                    event_name=event.event_name,
                    market_name="Correct Score",
                    market_type="CS",
                    selection_name=f["selection_name"],
                    odds=f["bookmaker_odds"],
                    bookie_prob=1.0 / f["bookmaker_odds"] if f["bookmaker_odds"] else 0.0,
                    model_prob=f["model_prob"],
                    fair_odds=f["fair_odds"],
                    edge=f["edge"],
                    lambda_home=result["lambda_home"],
                    lambda_away=result["lambda_away"],
                    model_version="poisson_dc_v1",
                    analysis_time=fetched_at,
                    classification=cs_cls,
                    bet_score=_bs(f["edge"], f["model_prob"]),
                    loss_dc=result.get("dc_fit_loss"),
                    entropy=result.get("entropy_dc"),
                    model_tag="cs_1_2" if is_12 else "",
                )

                # Mirror: when 1-2 is found, also save 2-1 if it qualifies
                if is_12:
                    mirror = next(
                        (row for row in cs_scan if row["selection_name"] == "2-1"),
                        None,
                    )
                    if (
                        mirror is not None
                        and mirror["bookmaker_odds"] >= 10.0
                        and mirror["edge"] >= 0.08
                    ):
                        mirror_cls = _classify(
                            market_type="CS",
                            edge=mirror["edge"],
                            model_prob=mirror["model_prob"],
                            odds=mirror["bookmaker_odds"],
                            loss_dc=result.get("dc_fit_loss"),
                            entropy=result.get("entropy_dc"),
                        )
                        save_value_bet(
                            dutching_conn,
                            event_id=event.event_id,
                            event_name=event.event_name,
                            market_name="Correct Score",
                            market_type="CS",
                            selection_name="2-1",
                            odds=mirror["bookmaker_odds"],
                            bookie_prob=1.0 / mirror["bookmaker_odds"] if mirror["bookmaker_odds"] else 0.0,
                            model_prob=mirror["model_prob"],
                            fair_odds=mirror["fair_odds"],
                            edge=mirror["edge"],
                            lambda_home=result["lambda_home"],
                            lambda_away=result["lambda_away"],
                            model_version="poisson_dc_v1",
                            analysis_time=fetched_at,
                            classification=mirror_cls,
                            bet_score=_bs(mirror["edge"], mirror["model_prob"]),
                            loss_dc=result.get("dc_fit_loss"),
                            entropy=result.get("entropy_dc"),
                            model_tag="cs_2_1",
                        )
                        logging.info(
                            "Mirror 2-1 saved for %s: odds=%.1f edge=%.1f%%",
                            event.event_name, mirror["bookmaker_odds"], mirror["edge"] * 100,
                        )

        _print_event_header(
            result["fit_loss"],
            result["dc_fit_loss"],
            result["dc_rho"],
            result["market_probs"],
            result["model_probs"],
            result["fit_mode"],
            result["loss_1x2"],
            result["loss_ou"],
            result["loss_btts"],
            result["loss_penalty"],
        )
        _print_dc_comparison(
            result["market_probs"],
            result["model_probs"],
            result["dc_model_probs"],
            result["dc_rho"],
            result["dc_top_scores"],
        )
        _print_btts_dc_analysis(result)
        _print_combo_analysis(result)
        _print_cs_scan(cs_scan)
        _print_cs_findings(cs_findings)

        if findings:
            _print_findings(findings)
            from odds_market_analyzer.bet_classifier import ACTIONABLE, WATCHLIST as _WL
            total_actionable += sum(1 for f in findings if f.get("classification") in ACTIONABLE)
            total_watchlist  += sum(1 for f in findings if f.get("classification") == _WL)
            total_standard_findings += len(findings)
        total_cs_findings += len(cs_findings)
        if not findings and not cs_findings:
            no_value += 1

    # ── summary ───────────────────────────────────────────────────────────────
    total_findings = total_standard_findings + total_cs_findings
    print(f"\n{'─' * 55}")
    print(f"Total value findings : {total_findings}")
    print(f"  Standard (HUB/OU/BTTS) : {total_standard_findings}")
    print(f"    Actionable (VALUE_STRONG/OK) : {total_actionable}")
    print(f"    Watchlist                    : {total_watchlist}")
    print(f"  Correct score          : {total_cs_findings}")
    print(f"No value found       : {no_value}")
    if skipped:
        print(f"Skipped ({len(skipped)}):")
        for name, reason in skipped:
            print(f"  - {name}: {reason}")

    # ── log summary ───────────────────────────────────────────────────────────
    analysed = len(events) - len(skipped)
    _write_log(
        args.log_file,
        f"OK   date={for_date}"
        f"  events={len(events)}"
        f"  analysed={analysed}"
        f"  skipped={len(skipped)}"
        f"  findings={total_standard_findings}"
        f"  cs_findings={total_cs_findings}",
    )


if __name__ == "__main__":
    main()
