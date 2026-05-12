"""
Flask dashboard for the dutching system.

Reads directly from dutching.db (read-only) and exposes:
  GET /                         – main dashboard page
  GET /api/alerts               – health / data-quality issues
  GET /api/performance          – findings + value-bets stats (?period=7d|30d|all)
  GET /api/per-market           – breakdown by market type
  GET /api/per-league           – breakdown by competition code
  GET /api/bankroll             – flat vs kelly bankroll time series
  GET /api/calibration          – edge-bucket calibration chart data
  GET /api/upcoming             – next 48 h findings + value bets
  GET /api/odds-history/<id>    – odds history for one event
  GET /api/clv                  – value_bets_clv view data

Usage
-----
  python dashboard/app.py --db dutching.db --port 5001
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from typing import Generator

from flask import Flask, jsonify, render_template, request, Response

# ── Add project root to sys.path so we can import backtest.py ─────────────────
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from backtest import run_backtest, _market_key, _infer_win  # type: ignore[import]

app = Flask(__name__)
# ── Competition code → full name ──────────────────────────────────────────────
_LEAGUE_NAMES: dict[str, str] = {
    "PL":  "Premier League",
    "ELC": "Championship",
    "ENL": "League One",
    "EED": "League Two",
    "FL1": "Ligue 1",
    "EL1": "Ligue 2",
    "EL2": "Ligue 3",
    "BL1": "Bundesliga",
    "BL2": "2. Bundesliga",
    "PD":  "La Liga",
    "SD":  "Segunda División",
    "SA":  "Serie A",
    "SB":  "Serie B",
    "PPL": "Primeira Liga",
    "DED": "Eredivisie",
    "CL":  "Champions League",
    "EL":  "Europa League",
    "EC":  "European Championship",
    "WC":  "World Cup",
    "NES": "Eliteserien",
    "BSA": "Brasileirão",
    "CLI": "Copa Libertadores",
}

# Maps any alias/manual name → canonical name used in OU analysis
_LEAGUE_NORMALIZE: dict[str, str] = {
    # Bundesliga
    "BL1":                          "Bundesliga",
    "Bundesliga":                   "Bundesliga",
    "Tyskland - Bundesliga":        "Bundesliga",
    "2. Bundesliga":                "2. Bundesliga",
    "2. Bundesliga - Germany":      "2. Bundesliga",
    "BL2":                          "2. Bundesliga",
    # Spanish divisions
    "PD":                           "La Liga",
    "SPD2":                         "Segunda División",
    # Premier League
    "PL":                           "Premier League",
    "Premier League":               "Premier League",
    # Championship / League One / Two
    "ELC":                          "Championship",
    "Championship":                 "Championship",
    "England - Championship":       "Championship",
    "ENL":                          "League One",
    "League One":                   "League One",
    "England - League One":         "League One",
    "EED":                          "League Two",
    "England - League Two":         "League Two",
    # Ligue 1
    "FL1":                          "Ligue 1",
    "France - Ligue 1":             "Ligue 1",
    "Ligue 1":                      "Ligue 1",
    # Eredivisie
    "DED":                          "Eredivisie",
    "Eredivisie":                   "Eredivisie",
    "Netherlands - Eredivisie":     "Eredivisie",
    "Nederland - Eredivisie":       "Eredivisie",
    # Scottish Prem
    "SPL":                          "Scottish Premiership",
    "Scottish Premiership":         "Scottish Premiership",
    "Scotland - Scottish Premiership": "Scottish Premiership",
    # Belgian Pro League
    "BPL":                          "Belgian Pro League",
    # Danish Superliga
    "Danish Superliga":             "Danish Superliga",
    "Superliga - Denmark":          "Danish Superliga",
    # Eliteserien
    "NES":                          "Eliteserien",
    "Eliteserien":                  "Eliteserien",
    "Norge - Eliteserien":          "Eliteserien",
    # Allsvenskan
    "Allsvenskan":                  "Allsvenskan",
    "Sverige - Allsvenskan":        "Allsvenskan",
    # MLS
    "MLS":                          "MLS",
    "MLS - USA":                    "MLS",
    "USA - MLS":                    "MLS",
    # A-League
    "A-League":                     "A-League",
    "Australia - A-League":         "A-League",
    # La Liga / Segunda / Primera Fed
    "Segunda Division":             "Segunda División",
    "Spania - Segunda Division":    "Segunda División",
    "Primera Federación":           "Primera Federación",
    # Serie A / B
    "SA":                           "Serie A",
    "SB":                           "Serie B",
    "Serie B":                      "Serie B",
    "Italy - Serie B":              "Serie B",
    "Serie B - Italy":              "Serie B",
    "Brasil - Serie B":             "Serie B Brazil",
    # Champions / Europa / Conference
    "CL":                           "Champions League",
    "Champions League":             "Champions League",
    "Internasjonal klubb - UEFA Champions League": "Champions League",
    "EL":                           "Europa League",
    "UEFA Europa League":           "Europa League",
    "Internasjonal klubb - UEFA Europa League": "Europa League",
    "ECL":                          "Conference League",
    "UEFA Conference League":       "Conference League",
    "UEFA Conference League - Europe": "Conference League",
    # Turkish
    "TSL":                          "Turkish Süper Lig",
    "Turkish Süper Lig":            "Turkish Süper Lig",
    # Saudi
    "Saudi Pro League":             "Saudi Pro League",
    "Saudi Pro League - Saudi Arabia": "Saudi Pro League",
    # Belgian
    "Belgian Pro League":           "Belgian Pro League",
    # Portuguese
    "PPL":                          "Primeira Liga",
    # USL / lower
    "USL League One":               "USL League One",
    # Norwegian Cup
    "Norwegian Cup":                "Norwegian Cup",
    # Swedish Cup
    "Swedish Cup":                  "Swedish Cup",
    # FA Cup
    "FA Cup":                       "FA Cup",
    "England FA Cup - England":     "FA Cup",
    # Austrian Bundesliga
    "Austrian Bundesliga":          "Austrian Bundesliga",
    "Bundesliga - Austria":         "Austrian Bundesliga",
    "Toppserien, Women":            "Toppserien (W)",
    "AFC Women's Asian Cup":        "AFC Women's Asian Cup",
    "International":                "International",
    "Betano":                       "Betano Cup",
}

def _normalize_league(league: str) -> str:
    """Return canonical league name, falling back to the input."""
    return _LEAGUE_NORMALIZE.get(league, league)


def _league_aliases(canonical: str) -> list[str]:
    """Return all raw keys that normalize to this canonical name, plus the name itself."""
    aliases = [k for k, v in _LEAGUE_NORMALIZE.items() if v == canonical]
    if canonical not in aliases:
        aliases.append(canonical)
    return aliases

# ── CS model score weights ─────────────────────────────────────────────────────
_CS_SCORE_WEIGHTS: dict[str, int] = {
    "1-2": 3,
    "2-1": 2,
    "2-2": 1,
    "1-1": 0,
    "0-1": -1,
    "0-2": -1,
    "1-3": -2,
}

_CS_GOOD_LEAGUES: dict[str, int] = {
    "USA - MLS":               2,
    "MLS":                     2,
    "England - League One":    2,
    "ENL":                     2,
    "England - League Two":    2,
    "EED":                     2,
    "Scottish Premiership":    2,
    "Scotland - Scottish Premiership": 2,
    "Australia - A-League":    2,
    "SA":                      1,   # Serie A
}


def _cs_model_score(row: dict) -> int | None:
    """
    Compute CS model score for a value_bet row.
    Returns None if not a qualifying CS bet (not CS market, wrong selection, odds<=10, edge<=8%).

    @param row: dict with market_type, selection_name, odds, edge, tournament_name, competition_code
    @return: integer score or None
    """
    if row.get("market_type") != "CS":
        return None
    sel = row.get("selection_name", "")
    odds = row.get("odds") or 0.0
    edge = row.get("edge") or 0.0
    if odds <= 10.0 or edge <= 0.08:
        return None

    cs_score   = _CS_SCORE_WEIGHTS.get(sel, 0)
    edge_score = 1 if edge >= 0.08 else 0

    o = float(odds)
    if 18.0 <= o <= 24.0:
        odds_score = 2
    elif (14.0 <= o < 18.0) or (24.0 < o <= 30.0):
        odds_score = 1
    else:
        odds_score = 0

    league = row.get("tournament_name") or row.get("competition_code") or ""
    league_score = _CS_GOOD_LEAGUES.get(league, 0)

    return cs_score + edge_score + odds_score + league_score


_1X2_GOOD_LEAGUES: set[str] = {
    "SA", "Serie A",
    "ELC", "Championship",
}


def _1x2_model_score(row: dict) -> int | None:
    """
    Compute 1X2 model score for a value_bet row.
    Returns None if not a qualifying 1X2 bet.
    Play signal if score >= 3.

    Scoring:
      +2  selection is Away
      +2  4.0 <= odds <= 5.0
      +1  edge > 8 %
      +1  league in Serie A / Championship

    @param row: dict with market_type, selection_name, odds, edge,
                tournament_name, competition_code, event_name
    @return: integer score or None
    """
    if row.get("market_type") != "1X2":
        return None

    sel   = (row.get("selection_name") or "").strip()
    odds  = row.get("odds")  or 0.0
    edge  = row.get("edge")  or 0.0
    event = (row.get("event_name") or "")

    # Classify Home / Draw / Away from selection_name vs event_name
    s = sel.lower()
    if s in ("uavgjort", "draw", "x"):
        side = "draw"
    else:
        parts = event.split(" - ", 1)
        home_t = parts[0].strip().lower() if len(parts) == 2 else ""
        away_t = parts[1].strip().lower() if len(parts) == 2 else ""

        def _ov(a: str, b: str) -> int:
            return sum(1 for w in a.split() if w in b.split())

        if s in home_t or home_t in s:
            side = "home"
        elif s in away_t or away_t in s:
            side = "away"
        elif _ov(s, home_t) >= _ov(s, away_t):
            side = "home"
        else:
            side = "away"

    score = 0

    if side == "away":
        score += 2

    if 4.0 <= odds <= 5.0:
        score += 2

    if edge > 0.08:
        score += 1

    league = row.get("tournament_name") or row.get("competition_code") or ""
    if league in _1X2_GOOD_LEAGUES:
        score += 1

    return score


_DB_PATH: str = "dutching.db"


@contextmanager
def _db() -> Generator[sqlite3.Connection, None, None]:
    """Open dutching.db in read-only WAL mode."""
    conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


# ── Utilities ─────────────────────────────────────────────────────────────────

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _period_from(period: str) -> str | None:
    """
    Convert period string to ISO date-from string.

    @param period: "7d", "30d", or "all"
    @return: ISO date string or None for "all"
    """
    if period == "7d":
        return (_now_utc() - timedelta(days=7)).strftime("%Y-%m-%d")
    if period == "30d":
        return (_now_utc() - timedelta(days=30)).strftime("%Y-%m-%d")
    return None


def _dedup_bt_rows(rows: list) -> list:
    """
    Remove duplicate findings that represent the same bet.

    The system may create multiple findings rows for the same event/selection
    (e.g. when the scanner runs repeatedly). Keep only the one with the
    highest edge per (event_name, start_time, selection) key.

    @param rows: raw BacktestRow list from run_backtest
    @return: deduplicated list
    @throws: nothing
    """
    seen: dict[tuple, object] = {}
    for row in rows:
        key = (row.event_name, row.start_time, row.target_selection_name)
        if key not in seen or row.edge > seen[key].edge:
            seen[key] = row
    return list(seen.values())


def _vb_match_rows(
    conn: sqlite3.Connection,
    market_type: str,
    competition_code: str | None = None,
) -> list[dict]:
    """
    Fetch value_bets match rows for a given market_type key.

    Optionally filtered to a single competition_code via the
    nt_event_result_link / fd_matches join.

    @param conn: open read-only sqlite3 connection
    @param market_type: display key e.g. "CS", "1X2", "OU2.5"
    @param competition_code: optional league filter
    @return: list of match-row dicts
    @throws: nothing
    """
    if competition_code:
        sql = """
            SELECT vbr.event_name, vbr.start_time, vbr.selection_name,
                   vbr.market_type, vbr.model_pick_odds AS odds,
                   vbr.edge, vbr.home_goals, vbr.away_goals, vbr.won
            FROM value_bets_results vbr
            JOIN nt_event_result_link l ON l.nt_event_id = vbr.event_id
            JOIN fd_matches m           ON m.fd_match_id  = l.fd_match_id
            WHERE m.competition_code = ?
        """
        params: list = [competition_code]
    else:
        sql = """
            SELECT event_name, start_time, selection_name,
                   market_type, model_pick_odds AS odds,
                   edge, home_goals, away_goals, won
            FROM value_bets_results
        """
        params = []

    rows = conn.execute(sql, params).fetchall()

    _CS12_MIN_ODDS = 10.0
    _CS12_MIN_EDGE  = 0.08

    # Deduplicate by (event_name, start_time, selection_name), highest edge wins
    seen: dict[tuple, dict] = {}
    for r in rows:
        mkt = r["market_type"] or ""
        sel = r["selection_name"] or ""
        odds = r["odds"] or 0.0
        edge_val = r["edge"] or 0.0

        # Determine which key(s) this row belongs to
        keys_for_row: list[str] = []
        if mkt == "CS" and sel == "1-2" and odds > _CS12_MIN_ODDS and edge_val > _CS12_MIN_EDGE:
            keys_for_row.append("CS_1_2")
        keys_for_row.append(_market_key(mkt, sel))

        if market_type not in keys_for_row:
            continue

        h, a = r["home_goals"], r["away_goals"]
        score = f"{h}\u2013{a}" if h is not None else "\u2013"
        entry = {
            "event_name": r["event_name"],
            "start_time": r["start_time"],
            "selection":  sel,
            "odds":       odds,
            "edge":       round(edge_val, 4),
            "score":      score,
            "won":        r["won"],
        }
        key = (r["event_name"], r["start_time"], sel)
        if key not in seen or entry["edge"] > seen[key]["edge"]:
            seen[key] = entry
    return list(seen.values())


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/favicon.ico")
def favicon() -> Response:
    """Suppress 404 for favicon requests."""
    return Response(status=204)

@app.route("/")
def index() -> str:
    """
    Render the main dashboard page.

    @return: rendered HTML string
    """
    return render_template("index.html")


# ── Fase 1 – Alerts / health ─────────────────────────────────────────────────

@app.route("/api/alerts")
def api_alerts() -> Response:
    """
    Return system health indicators as JSON.

    Checks:
      - value_bets without nt_results (missing results)
      - findings without nt_event_result_link (unlinked)
      - fd_matches not FINISHED > 150 minutes after scheduled start
      - staleness: last fetched_at from events + fd_matches

    @return: JSON response with alert counts and timestamps
    @throws: 500 on database error
    """
    with _db() as conn:
        # Missing results: value_bets whose event has no nt_results row
        missing_results = conn.execute("""
            SELECT COUNT(DISTINCT vb.event_id)
            FROM value_bets vb
            LEFT JOIN nt_results nr ON nr.event_id = vb.event_id
            WHERE nr.event_id IS NULL
              AND vb.event_id IN (SELECT event_id FROM events)
        """).fetchone()[0]

        # Unlinked findings: no nt_event_result_link row
        unlinked_findings = conn.execute("""
            SELECT COUNT(DISTINCT f.event_id)
            FROM findings f
            LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
            WHERE l.nt_event_id IS NULL
        """).fetchone()[0]

        # Stale fd_matches: status != FINISHED after 150 minutes past utc_date
        stale_matches = conn.execute("""
            SELECT COUNT(*)
            FROM fd_matches
            WHERE status NOT IN ('FINISHED', 'POSTPONED', 'CANCELLED')
              AND datetime(utc_date, '+150 minutes') < datetime('now')
        """).fetchone()[0]

        # Last fetched_at from events
        last_events = conn.execute(
            "SELECT MAX(fetched_at) FROM events"
        ).fetchone()[0]

        # Last fetched_at from fd_matches
        last_fd = conn.execute(
            "SELECT MAX(fetched_at) FROM fd_matches"
        ).fetchone()[0]

    def _staleness_minutes(ts: str | None) -> int | None:
        if not ts:
            return None
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int((_now_utc() - dt).total_seconds() / 60)
        except ValueError:
            return None

    return jsonify({
        "missing_results": missing_results,
        "unlinked_findings": unlinked_findings,
        "stale_matches": stale_matches,
        "last_events_fetched_at": last_events,
        "last_fd_fetched_at": last_fd,
        "events_stale_minutes": _staleness_minutes(last_events),
        "fd_stale_minutes": _staleness_minutes(last_fd),
    })


# ── Fase 2 – Performance ─────────────────────────────────────────────────────

@app.route("/api/performance")
def api_performance() -> Response:
    """
    Return aggregated backtest stats for findings and value bets.

    Query params:
      period : "7d" | "30d" | "all"  (default "all")

    @return: JSON with findings and value_bets sub-objects
    @throws: 500 on database error
    """
    period = request.args.get("period", "all")
    date_from = _period_from(period)

    # ── Findings via run_backtest ─────────────────────────────────────────────
    with sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True) as conn:
        _, summary = run_backtest(conn, date_from=date_from)

    findings_pl = summary.actual_roi * summary.evaluable if summary.evaluable else 0.0

    # ── Value bets via view ───────────────────────────────────────────────────
    with _db() as conn:
        vb_sql = """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN won = 1 THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN won IS NOT NULL THEN 1 ELSE 0 END) AS evaluable,
                AVG(CASE WHEN won IS NOT NULL THEN profit ELSE NULL END) AS avg_roi,
                SUM(CASE WHEN profit IS NOT NULL THEN profit ELSE 0 END) AS total_pl
            FROM value_bets_results
            WHERE 1=1
        """
        params: list = []
        if date_from:
            vb_sql += " AND start_time >= ?"
            params.append(date_from)

        row = conn.execute(vb_sql, params).fetchone()

    vb_total = row["total"] or 0
    vb_evaluable = row["evaluable"] or 0
    vb_wins = row["wins"] or 0
    vb_roi = row["avg_roi"] if row["avg_roi"] is not None else 0.0
    vb_pl = row["total_pl"] if row["total_pl"] is not None else 0.0

    return jsonify({
        "period": period,
        "findings": {
            "total": summary.total,
            "evaluable": summary.evaluable,
            "wins": summary.wins,
            "losses": summary.losses,
            "hit_rate": round(summary.hit_rate, 4),
            "actual_roi": round(summary.actual_roi, 4),
            "mean_edge": round(summary.mean_edge, 4),
            "pl_units": round(findings_pl, 2),
        },
        "value_bets": {
            "total": vb_total,
            "evaluable": vb_evaluable,
            "wins": vb_wins,
            "hit_rate": round(vb_wins / vb_evaluable, 4) if vb_evaluable else 0.0,
            "actual_roi": round(vb_roi, 4),
            "pl_units": round(vb_pl, 2),
        },
    })


# ── Fase 3 – Per-market ───────────────────────────────────────────────────────

@app.route("/api/per-market")
def api_per_market() -> Response:
    """
    Return backtest breakdown by market type (findings + value_bets combined).

    @return: JSON list with one entry per market type
    @throws: 500 on database error
    """
    with _db() as conn:
        rows, _ = run_backtest(conn)
        rows = _dedup_bt_rows(rows)

        # Also pull value_bets results from the view
        vb_rows = conn.execute("""
            SELECT market_type, selection_name, model_pick_odds AS odds, edge, won
            FROM value_bets_results
            WHERE won IS NOT NULL
        """).fetchall()

    # CS_1_2_model thresholds
    _CS12_MIN_ODDS = 10.0
    _CS12_MIN_EDGE = 0.08

    market_map: dict[str, dict] = {}

    # findings
    for row in rows:
        if row.won is None:
            continue
        key = _market_key(row.target_market_name, row.target_selection_name)
        entry = market_map.setdefault(key, {"market_type": key, "evaluable": 0, "wins": 0, "roi_sum": 0.0})
        entry["evaluable"] += 1
        entry["roi_sum"] += row.target_odds - 1.0 if row.won else -1.0
        if row.won:
            entry["wins"] += 1

    # value_bets
    for vb in vb_rows:
        mkt  = vb["market_type"] or ""
        sel  = vb["selection_name"] or ""
        odds = vb["odds"] or 0.0
        edge = vb["edge"] or 0.0

        if mkt == "CS":
            # CS_1_2_model strategy: 1-2 with edge > 8% and odds > 10
            if sel == "1-2" and odds > _CS12_MIN_ODDS and edge > _CS12_MIN_EDGE:
                key = "CS_1_2"
                entry = market_map.setdefault(key, {"market_type": key, "evaluable": 0, "wins": 0, "roi_sum": 0.0})
                entry["evaluable"] += 1
                entry["roi_sum"] += odds - 1.0 if vb["won"] else -1.0
                if vb["won"]:
                    entry["wins"] += 1
        key = _market_key(mkt, sel)
        entry = market_map.setdefault(key, {"market_type": key, "evaluable": 0, "wins": 0, "roi_sum": 0.0})
        entry["evaluable"] += 1
        entry["roi_sum"] += odds - 1.0 if vb["won"] else -1.0
        if vb["won"]:
            entry["wins"] += 1

    result = []
    for entry in sorted(market_map.values(), key=lambda x: x["market_type"]):
        ev = entry["evaluable"]
        result.append({
            "market_type": entry["market_type"],
            "evaluable": ev,
            "wins": entry["wins"],
            "hit_rate": round(entry["wins"] / ev, 4) if ev else 0.0,
            "roi": round(entry["roi_sum"] / ev, 4) if ev else 0.0,
            "pl_units": round(entry["roi_sum"], 2),
        })

    # Add strategy tag as a synthetic market row
    with _db() as conn:
        tag_map: dict[int, list[str]] = {}
        for fid, tag in conn.execute(
            "SELECT finding_id, strategy_tag FROM finding_strategies"
        ).fetchall():
            tag_map.setdefault(fid, []).append(tag)
    with sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True) as conn:
        all_bt, _ = run_backtest(conn)
    all_bt = _dedup_bt_rows(all_bt)
    all_strat_tags = sorted({tag for tags in tag_map.values() for tag in tags})
    for strat_tag in all_strat_tags:
        strat_rows = [r for r in all_bt if strat_tag in tag_map.get(r.finding_id, []) and r.won is not None]
        if not strat_rows:
            continue
        s_wins = sum(1 for r in strat_rows if r.won)
        s_roi  = sum((r.target_odds - 1.0) if r.won else -1.0 for r in strat_rows)
        ev = len(strat_rows)
        result.append({
            "market_type": strat_tag,
            "evaluable":   ev,
            "wins":        s_wins,
            "hit_rate":    round(s_wins / ev, 4) if ev else 0.0,
            "roi":         round(s_roi / ev, 4) if ev else 0.0,
            "pl_units":    round(s_roi, 2),
        })

    return jsonify(result)


# ── Fase 3 – Per-league ───────────────────────────────────────────────────────

@app.route("/api/per-league")
def api_per_league() -> Response:
    """
    Return findings stats broken down by competition code, including
    hit rate, ROI and avg goals per league.

    @return: JSON list, one entry per competition_code, sorted by evaluable desc
    @throws: 500 on database error
    """
    # Fetch competition_code per finding via the link table, with tournament_name fallback
    with _db() as conn:
        meta_rows = conn.execute("""
            SELECT
                f.id                                  AS finding_id,
                m.competition_code,
                e.tournament_name,
                AVG(m.home_goals + m.away_goals)
                    OVER (PARTITION BY COALESCE(m.competition_code, e.tournament_name, 'UNKNOWN')) AS avg_goals
            FROM findings f
            JOIN events e ON e.event_id = f.event_id
            LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
            LEFT JOIN fd_matches m           ON m.fd_match_id  = l.fd_match_id
        """).fetchall()

    finding_to_league = {
        r["finding_id"]: _normalize_league(r["competition_code"] or r["tournament_name"] or "UNKNOWN")
        for r in meta_rows
    }
    avg_goals_by_league = {
        _normalize_league(r["competition_code"] or r["tournament_name"] or "UNKNOWN"): r["avg_goals"]
        for r in meta_rows
    }

    with sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True) as conn:
        bt_rows, _ = run_backtest(conn)
    bt_rows = _dedup_bt_rows(bt_rows)

    league_map: dict[str, dict] = {}
    for row in bt_rows:
        league = _normalize_league(finding_to_league.get(row.finding_id, "UNKNOWN"))
        entry = league_map.setdefault(league, {
            "competition_code": league,
            "total": 0, "evaluable": 0, "wins": 0, "roi_sum": 0.0,
        })
        entry["total"] += 1
        if row.won is None:
            continue
        entry["evaluable"] += 1
        pnl = row.target_odds - 1.0 if row.won else -1.0
        entry["roi_sum"] += pnl
        if row.won:
            entry["wins"] += 1

    result = []
    for entry in sorted(league_map.values(), key=lambda x: x["evaluable"], reverse=True):
        ev = entry["evaluable"]
        league = entry["competition_code"]
        if league == "UNKNOWN":
            continue
        result.append({
            "competition_code": league,
            "total": entry["total"],
            "evaluable": ev,
            "wins": entry["wins"],
            "hit_rate": round(entry["wins"] / ev, 4) if ev else None,
            "roi": round(entry["roi_sum"] / ev, 4) if ev else None,
            "pl_units": round(entry["roi_sum"], 2),
            "avg_goals": round(avg_goals_by_league.get(league) or 0, 2),
            "league_name": _LEAGUE_NAMES.get(league, league),
        })

    return jsonify(result)


# ── Strategy tracking ─────────────────────────────────────────────────────────

@app.route("/api/strategy/<tag>")
def api_strategy(tag: str) -> Response:
    """
    Return detailed tracking for findings tagged with model_tag = <tag>.

    Response: {
      stats: { total, evaluable, wins, hit_rate, pl_units, roi, avg_odds, avg_edge },
      series: [{ bet_num, date, won, odds, pl, cumulative_pl }],
      rolling: [{ bet_num, date, rolling_roi, rolling_hit, n }]
    }

    @param tag: model_tag value, e.g. "OU_P_2.8_4.0_E15"
    @return: JSON response
    @throws: 500 on database error
    """
    with sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True) as conn:
        bt_rows, _ = run_backtest(conn)
    bt_rows = _dedup_bt_rows(bt_rows)

    # Map finding_id → list of strategy tags (supports multi-strategy membership)
    with _db() as conn:
        tag_map: dict[int, list[str]] = {}
        for fid, t in conn.execute(
            "SELECT finding_id, strategy_tag FROM finding_strategies"
        ).fetchall():
            tag_map.setdefault(fid, []).append(t)

    # Filter to this tag, evaluated only
    tagged = [r for r in bt_rows if tag in tag_map.get(r.finding_id, [])]
    evaluated = [r for r in tagged if r.won is not None]
    evaluated.sort(key=lambda r: r.start_time)

    wins = sum(1 for r in evaluated if r.won)
    n_eval = len(evaluated)
    pl_list = [(r.target_odds - 1.0) if r.won else -1.0 for r in evaluated]
    total_pl = sum(pl_list)

    stats = {
        "total":     len(tagged),
        "evaluable": n_eval,
        "wins":      wins,
        "hit_rate":  round(wins / n_eval, 4) if n_eval else None,
        "pl_units":  round(total_pl, 2),
        "roi":       round(total_pl / n_eval, 4) if n_eval else None,
        "avg_odds":  round(sum(r.target_odds for r in tagged) / len(tagged), 2) if tagged else None,
        "avg_edge":  round(sum(r.edge for r in tagged) / len(tagged), 4) if tagged else None,
    }

    # Per-bet series
    cum_pl = 0.0
    series = []
    for i, (row, pl) in enumerate(zip(evaluated, pl_list), start=1):
        cum_pl += pl
        series.append({
            "bet_num":       i,
            "date":          row.start_time[:10],
            "event":         row.event_name,
            "won":           row.won,
            "odds":          round(row.target_odds, 2),
            "pl":            round(pl, 2),
            "cumulative_pl": round(cum_pl, 2),
        })

    # Rolling window (20 bets)
    window = 20
    rolling = []
    for i in range(len(series)):
        start = max(0, i - window + 1)
        window_pls = pl_list[start:i + 1]
        window_wins = sum(1 for r in evaluated[start:i + 1] if r.won)
        n_w = len(window_pls)
        rolling_pl = sum(window_pls)
        rolling.append({
            "bet_num":     i + 1,
            "date":        evaluated[i].start_time[:10],
            "rolling_roi": round(rolling_pl / n_w * 100, 1) if n_w else None,
            "rolling_hit": round(window_wins / n_w * 100, 1) if n_w else None,
            "n":           n_w,
        })

    return jsonify({"stats": stats, "series": series, "rolling": rolling})


# ── Segment chart (shared helper + endpoint) ──────────────────────────────────

def _build_chart_data(evaluated: list) -> dict:
    """Build series and rolling-window data from a sorted list of BacktestRow.

    @param evaluated: List of BacktestRow with won != None, sorted by start_time.
    @return: dict with keys 'stats', 'series', 'rolling'.
    """
    wins = sum(1 for r in evaluated if r.won)
    n_eval = len(evaluated)
    pl_list = [(r.target_odds - 1.0) if r.won else -1.0 for r in evaluated]
    total_pl = sum(pl_list)

    stats = {
        "evaluable": n_eval,
        "wins":      wins,
        "hit_rate":  round(wins / n_eval, 4) if n_eval else None,
        "pl_units":  round(total_pl, 2),
        "roi":       round(total_pl / n_eval, 4) if n_eval else None,
    }

    cum_pl = 0.0
    series = []
    for i, (row, pl) in enumerate(zip(evaluated, pl_list), start=1):
        cum_pl += pl
        series.append({
            "bet_num":       i,
            "date":          row.start_time[:10],
            "event":         row.event_name,
            "won":           row.won,
            "odds":          round(row.target_odds, 2),
            "pl":            round(pl, 2),
            "cumulative_pl": round(cum_pl, 2),
        })

    window = 20
    rolling = []
    for i in range(len(series)):
        start = max(0, i - window + 1)
        window_pls = pl_list[start:i + 1]
        window_wins = sum(1 for r in evaluated[start:i + 1] if r.won)
        n_w = len(window_pls)
        rolling.append({
            "bet_num":     i + 1,
            "date":        evaluated[i].start_time[:10],
            "rolling_roi": round(sum(window_pls) / n_w * 100, 1) if n_w else None,
            "rolling_hit": round(window_wins / n_w * 100, 1) if n_w else None,
            "n":           n_w,
        })

    return {"stats": stats, "series": series, "rolling": rolling}


def _build_chart_data_dicts(rows: list[dict]) -> dict:
    """
    Build series and rolling-window chart data from a sorted list of dicts.

    @param rows: List of dicts with keys: won (bool), odds (float),
                 start_time (str), event_name (str). Must be sorted by start_time.
    @return: dict with keys 'stats', 'series', 'rolling'.
    """
    wins = sum(1 for r in rows if r["won"])
    n_eval = len(rows)
    pl_list = [(r["odds"] - 1.0) if r["won"] else -1.0 for r in rows]
    total_pl = sum(pl_list)

    stats = {
        "evaluable": n_eval,
        "wins":      wins,
        "hit_rate":  round(wins / n_eval, 4) if n_eval else None,
        "pl_units":  round(total_pl, 2),
        "roi":       round(total_pl / n_eval, 4) if n_eval else None,
    }

    cum_pl = 0.0
    series = []
    for i, (row, pl) in enumerate(zip(rows, pl_list), start=1):
        cum_pl += pl
        series.append({
            "bet_num":       i,
            "date":          (row["start_time"] or "")[:10],
            "event":         row["event_name"],
            "won":           bool(row["won"]),
            "odds":          round(row["odds"], 2),
            "pl":            round(pl, 2),
            "cumulative_pl": round(cum_pl, 2),
        })

    window = 20
    rolling = []
    for i in range(len(series)):
        start = max(0, i - window + 1)
        window_pls = pl_list[start:i + 1]
        window_wins = sum(1 for r in rows[start:i + 1] if r["won"])
        n_w = len(window_pls)
        rolling.append({
            "bet_num":     i + 1,
            "date":        (rows[i]["start_time"] or "")[:10],
            "rolling_roi": round(sum(window_pls) / n_w * 100, 1) if n_w else None,
            "rolling_hit": round(window_wins / n_w * 100, 1) if n_w else None,
            "n":           n_w,
        })

    return {"stats": stats, "series": series, "rolling": rolling}


@app.route("/api/segment-chart")
def api_segment_chart() -> Response:
    """
    Return cumulative P/L series and rolling ROI/hit for a table segment.

    Query params:
      type  – one of: market, league, ou-edge, ou-odds, ou-league,
                      ou-dir, ou-method, ou-line
      key   – the bucket/key value (e.g. "OU2.5", "PL", "15-20%")

    @return: JSON with stats, series, rolling (same shape as /api/strategy/<tag>)
    @throws: 400 on missing/invalid params, 500 on DB error
    """
    seg_type = request.args.get("type", "").strip()
    key      = request.args.get("key", "").strip()
    if not seg_type or not key:
        return jsonify({"error": "type and key are required"}), 400

    # ── OU segment types: use the same source as /api/ou-analysis ─────────────
    if seg_type.startswith("ou-"):
        with _db() as conn:
            raw = conn.execute("""
                SELECT
                    'dutch' AS method,
                    CASE WHEN f.target_selection_name LIKE '%nder%' THEN 'Under' ELSE 'Over' END AS direction,
                    '2.5' AS line,
                    f.target_odds AS odds, f.edge,
                    COALESCE(NULLIF(m.competition_code,''), NULLIF(e.tournament_name,''), 'UNKNOWN') AS league,
                    COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) AS home_goals,
                    COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals) AS away_goals,
                    f.start_time, f.event_name,
                    CASE
                        WHEN COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) IS NULL THEN NULL
                        WHEN f.target_selection_name LIKE '%nder%'
                             AND (COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals)
                                + COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals)) < 2.5 THEN 1
                        WHEN f.target_selection_name LIKE '%ver%'
                             AND (COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals)
                                + COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals)) > 2.5 THEN 1
                        ELSE 0
                    END AS won
                FROM findings f
                JOIN events e ON e.event_id = f.event_id
                LEFT JOIN nt_results nr          ON nr.event_id   = f.event_id
                LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
                LEFT JOIN fd_matches m           ON m.fd_match_id = l.fd_match_id
                WHERE f.target_market_name LIKE '%2.5%'
                  AND f.target_market_name NOT LIKE '%HUB%'

                UNION ALL

                
                SELECT
                    'poisson' AS method,
                    CASE WHEN vb.selection_name LIKE '%nder%' THEN 'Under' ELSE 'Over' END AS direction,
                    CASE
                        WHEN vb.market_name LIKE '%1.5%' OR vb.selection_name LIKE '%1.5%' THEN '1.5'
                        WHEN vb.market_name LIKE '%2.5%' OR vb.selection_name LIKE '%2.5%' THEN '2.5'
                        WHEN vb.market_name LIKE '%3.5%' OR vb.selection_name LIKE '%3.5%' THEN '3.5'
                        ELSE 'annen'
                    END AS line,
                    vb.odds, vb.edge,
                    COALESCE(NULLIF(m.competition_code,''), NULLIF(e.tournament_name,''), 'UNKNOWN') AS league,
                    nr.home_goals, nr.away_goals,
                    e.start_time, e.event_name,
                    CASE
                        WHEN nr.home_goals IS NULL THEN NULL
                        WHEN vb.market_name LIKE '%1.5%' OR vb.selection_name LIKE '%1.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<1.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>1.5 THEN 1 ELSE 0 END
                        WHEN vb.market_name LIKE '%2.5%' OR vb.selection_name LIKE '%2.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<2.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>2.5 THEN 1 ELSE 0 END
                        WHEN vb.market_name LIKE '%3.5%' OR vb.selection_name LIKE '%3.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<3.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>3.5 THEN 1 ELSE 0 END
                        ELSE NULL
                    END AS won
                FROM value_bets vb
                JOIN events e ON e.event_id = vb.event_id
                LEFT JOIN nt_results nr          ON nr.event_id   = vb.event_id 
                LEFT JOIN nt_event_result_link l ON l.nt_event_id = vb.event_id 
                LEFT JOIN fd_matches m           ON m.fd_match_id = l.fd_match_id
                WHERE vb.market_type = 'OU'

                ORDER BY start_time
            """).fetchall()

        def _ou_row_bucket(r) -> str | None:
            dim = seg_type[3:]  # strip "ou-"
            if dim == "edge":   return _edge_bucket(r["edge"] or 0.0)
            if dim == "odds":   return _odds_bucket(r["odds"] or 0.0)
            if dim == "league": return _normalize_league(r["league"] or "UNKNOWN")
            if dim == "dir":    return r["direction"]
            if dim == "method": return r["method"]
            if dim == "line":   return r["line"]
            return None

        ou_evaluated = [
            r for r in [dict(r) for r in raw]
            if r["won"] is not None and _ou_row_bucket(r) == key
        ]
        ou_evaluated.sort(key=lambda r: r.get("start_time") or "")

        if not ou_evaluated:
            return jsonify({"stats": {"evaluable": 0}, "series": [], "rolling": []})

        # Build series/rolling from ou_evaluated dicts (not BacktestRow)
        wins = sum(1 for r in ou_evaluated if r["won"])
        n_eval = len(ou_evaluated)
        pl_list = [(r["odds"] - 1.0) if r["won"] else -1.0 for r in ou_evaluated]
        total_pl = sum(pl_list)
        stats = {
            "evaluable": n_eval,
            "wins":      wins,
            "hit_rate":  round(wins / n_eval, 4) if n_eval else None,
            "pl_units":  round(total_pl, 2),
            "roi":       round(total_pl / n_eval, 4) if n_eval else None,
        }
        cum_pl = 0.0
        series = []
        for i, (r, pl) in enumerate(zip(ou_evaluated, pl_list), start=1):
            cum_pl += pl
            series.append({
                "bet_num": i,
                "date": (r.get("start_time") or "")[:10],
                "event": r.get("event_name", ""),
                "won":  bool(r["won"]),
                "odds": round(r["odds"], 2),
                "pl":   round(pl, 2),
                "cumulative_pl": round(cum_pl, 2),
            })
        window = 20
        rolling = []
        for i in range(len(series)):
            start = max(0, i - window + 1)
            w_pls = pl_list[start:i + 1]
            w_wins = sum(1 for r in ou_evaluated[start:i + 1] if r["won"])
            n_w = len(w_pls)
            rolling.append({
                "bet_num":     i + 1,
                "date":        (ou_evaluated[i].get("start_time") or "")[:10],
                "rolling_roi": round(sum(w_pls) / n_w * 100, 1) if n_w else None,
                "rolling_hit": round(w_wins / n_w * 100, 1) if n_w else None,
                "n": n_w,
            })
        return jsonify({"stats": stats, "series": series, "rolling": rolling})

    # ── market / league segment types: use bt_rows ────────────────────────────
    vb_extra: list[dict] = []
    tag_map: dict[int, list[str]] = {}
    with sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        bt_rows, _ = run_backtest(conn)
        if seg_type == "market":
            for fid, t in conn.execute(
                "SELECT finding_id, strategy_tag FROM finding_strategies"
            ).fetchall():
                tag_map.setdefault(fid, []).append(t)
            # Only fetch value_bets rows if this is a real market key, not a strategy tag
            all_strat_tags = {tag for tags in tag_map.values() for tag in tags}
            if key not in all_strat_tags:
                vb_extra = _vb_match_rows(conn, market_type=key)
    bt_rows = _dedup_bt_rows(bt_rows)

    # Build per-finding league mapping (needed for league / ou-league types)
    finding_to_league: dict[int, str] = {}
    if seg_type in ("league", "ou-league"):
        with _db() as conn:
            meta = conn.execute("""
                SELECT f.id AS finding_id, m.competition_code, e.tournament_name
                FROM findings f
                JOIN events e ON e.event_id = f.event_id
                LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
                LEFT JOIN fd_matches m ON m.fd_match_id = l.fd_match_id
            """).fetchall()
        finding_to_league = {
            r["finding_id"]: _normalize_league(r["competition_code"] or r["tournament_name"] or "UNKNOWN")
            for r in meta
        }

    def _row_bucket(row) -> str | None:
        """Return the bucket key for this row given seg_type."""
        if seg_type == "market":
            if tag_map:
                all_strat_tags = {tag for tags in tag_map.values() for tag in tags}
                if key in all_strat_tags:
                    return key if key in tag_map.get(row.finding_id, []) else None
            return _market_key(row.target_market_name, row.target_selection_name)
        if seg_type == "league":
            return finding_to_league.get(row.finding_id, "UNKNOWN")
        # OU dimension buckets
        e = row.edge or 0.0
        o = row.target_odds or 0.0
        if seg_type == "ou-edge":
            return _edge_bucket(e)
        if seg_type == "ou-odds":
            return _odds_bucket(o)
        if seg_type == "ou-league":
            return finding_to_league.get(row.finding_id, "UNKNOWN")
        if seg_type == "ou-dir":
            sel = (row.target_selection_name or "").lower()
            if "under" in sel:   return "Under"
            if "over" in sel:    return "Over"
            return None
        if seg_type == "ou-method":
            mf = (row.model_family or "").upper()
            if "OU_DUTCH" in mf: return "OU_DUTCH"
            if "RESULT" in mf:   return "RESULT_OU"
            return mf or "OTHER"
        if seg_type == "ou-line":
            return row.ou_line or "2.5"
        return None

    evaluated = [r for r in bt_rows if r.won is not None and _row_bucket(r) == key]

    if seg_type == "market":
        bt_keys = {(r.event_name, r.start_time, r.target_selection_name) for r in evaluated}
        combined: list[dict] = [
            {"event_name": r.event_name, "start_time": r.start_time,
             "won": r.won, "odds": r.target_odds}
            for r in evaluated
        ]
        for r in vb_extra:
            if r["won"] is None:
                continue
            if (r["event_name"], r["start_time"], r["selection"]) not in bt_keys:
                combined.append({
                    "event_name": r["event_name"],
                    "start_time": r["start_time"],
                    "won": bool(r["won"]),
                    "odds": r["odds"],
                })
        combined.sort(key=lambda r: r["start_time"])
        if not combined:
            return jsonify({"stats": {"evaluable": 0}, "series": [], "rolling": []})
        return jsonify(_build_chart_data_dicts(combined))

    evaluated.sort(key=lambda r: r.start_time)

    if not evaluated:
        return jsonify({"stats": {"evaluable": 0}, "series": [], "rolling": []})

    return jsonify(_build_chart_data(evaluated))


# ── OU 2.5 analyse ────────────────────────────────────────────────────────────

def _edge_bucket(edge: float) -> str:
    """Bucket edge value into a readable range string."""
    if edge < 0.05: return "0-5%"
    if edge < 0.10: return "5-10%"
    if edge < 0.15: return "10-15%"
    if edge < 0.20: return "15-20%"
    return "20%+"

def _odds_bucket(odds: float) -> str:
    """Bucket odds value into a readable range string."""
    if odds < 2.0: return "1.5-2.0"
    if odds < 2.5: return "2.0-2.5"
    if odds < 3.0: return "2.5-3.0"
    if odds < 4.0: return "3.0-4.0"
    return "4.0+"

def _ou_bucket_aggreg(rows_iter) -> list[dict]:
    """
    Aggregate a list of (key, won, odds, edge, goals) tuples into bucket stats.

    @param rows_iter: iterable of dict with keys: key, won, odds, edge, goals
    @return: list of dicts with bucket stats sorted by key
    """
    bmap: dict = {}
    for r in rows_iter:
        key = r["key"]
        e = bmap.setdefault(key, {"key": key, "n": 0, "n_eval": 0, "wins": 0,
                                   "roi_sum": 0.0, "odds_sum": 0.0, "edge_sum": 0.0,
                                   "goals_sum": 0.0, "goals_n": 0})
        e["n"] += 1
        e["odds_sum"] += r["odds"] or 0.0
        e["edge_sum"] += r["edge"] or 0.0
        if r["won"] is None:
            continue
        e["n_eval"] += 1
        e["roi_sum"] += (r["odds"] - 1.0) if r["won"] else -1.0
        if r["won"]:
            e["wins"] += 1
        if r["goals"] is not None:
            e["goals_sum"] += r["goals"]
            e["goals_n"] += 1

    result = []
    for e in sorted(bmap.values(), key=lambda x: x["key"]):
        n_eval = e["n_eval"]
        result.append({
            "bucket":     e["key"],
            "n":          e["n"],
            "n_eval":     n_eval,
            "wins":       e["wins"],
            "hit_rate":   round(e["wins"] / n_eval, 4) if n_eval else None,
            "roi":        round(e["roi_sum"] / n_eval, 4) if n_eval else None,
            "pl_units":   round(e["roi_sum"], 2),
            "avg_odds":   round(e["odds_sum"] / e["n"], 2) if e["n"] else None,
            "avg_edge":   round(e["edge_sum"] / e["n"] * 100, 1) if e["n"] else None,
            "avg_goals":  round(e["goals_sum"] / e["goals_n"], 2) if e["goals_n"] else None,
        })
    return result


@app.route("/api/ou-analysis")
def api_ou_analysis() -> Response:
    """
    OU analysis: edge/odds/league/direction/method/line breakdowns.
    Sources: findings (Dutch, always 2.5) + value_bets with market_type='OU' (all lines).

    @return: JSON with keys edge_buckets, odds_buckets, league_buckets,
             direction_buckets, method_buckets, line_buckets
    @throws: 500 on database error
    """
    with _db() as conn:
        raw = conn.execute("""
            SELECT
                'dutch'  AS method,
                CASE
                    WHEN f.target_selection_name LIKE '%nder%' THEN 'Under'
                    ELSE 'Over'
                END AS direction,
                '2.5'          AS line,
                f.target_odds  AS odds,
                f.edge,
                COALESCE(NULLIF(m.competition_code,''), NULLIF(e.tournament_name,''), 'UNKNOWN') AS league,
                COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) AS home_goals,
                COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals) AS away_goals,
                CASE
                    WHEN COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) IS NULL THEN NULL
                    WHEN f.target_selection_name LIKE '%nder%'
                         AND (COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) + COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals)) < 2.5 THEN 1
                    WHEN f.target_selection_name LIKE '%ver%'
                         AND (COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) + COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals)) > 2.5 THEN 1
                    ELSE 0
                END AS won
            FROM findings f
            JOIN events e ON e.event_id = f.event_id
            LEFT JOIN nt_results nr             ON nr.event_id    = f.event_id
            LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
            LEFT JOIN fd_matches m           ON m.fd_match_id  = l.fd_match_id
            WHERE f.target_market_name LIKE '%2.5%'
              AND f.target_market_name NOT LIKE '%HUB%'

            UNION ALL

            
                SELECT
                    'poisson' AS method,
                    CASE WHEN vb.selection_name LIKE '%nder%' THEN 'Under' ELSE 'Over' END AS direction,
                    CASE
                        WHEN vb.market_name LIKE '%1.5%' OR vb.selection_name LIKE '%1.5%' THEN '1.5'
                        WHEN vb.market_name LIKE '%2.5%' OR vb.selection_name LIKE '%2.5%' THEN '2.5'
                        WHEN vb.market_name LIKE '%3.5%' OR vb.selection_name LIKE '%3.5%' THEN '3.5'
                        ELSE 'annen'
                    END AS line,
                    vb.odds, vb.edge,
                    COALESCE(NULLIF(m.competition_code,''), NULLIF(e.tournament_name,''), 'UNKNOWN') AS league,
                    nr.home_goals, nr.away_goals,
                    CASE
                        WHEN nr.home_goals IS NULL THEN NULL
                        WHEN vb.market_name LIKE '%1.5%' OR vb.selection_name LIKE '%1.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<1.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>1.5 THEN 1 ELSE 0 END
                        WHEN vb.market_name LIKE '%2.5%' OR vb.selection_name LIKE '%2.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<2.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>2.5 THEN 1 ELSE 0 END
                        WHEN vb.market_name LIKE '%3.5%' OR vb.selection_name LIKE '%3.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<3.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>3.5 THEN 1 ELSE 0 END
                        ELSE NULL
                    END AS won
                FROM value_bets vb
                JOIN events e ON e.event_id = vb.event_id
                LEFT JOIN nt_results nr          ON nr.event_id   = vb.event_id 
                LEFT JOIN nt_event_result_link l ON l.nt_event_id = vb.event_id 
                LEFT JOIN fd_matches m           ON m.fd_match_id = l.fd_match_id
                WHERE vb.market_type = 'OU'

        """).fetchall()

    rows = [dict(r) for r in raw]
    goals = lambda r: (r["home_goals"] + r["away_goals"]) if r["home_goals"] is not None else None

    edge_rows   = [{"key": _edge_bucket(r["edge"]),   "won": r["won"], "odds": r["odds"], "edge": r["edge"], "goals": goals(r)} for r in rows]
    odds_rows   = [{"key": _odds_bucket(r["odds"]),   "won": r["won"], "odds": r["odds"], "edge": r["edge"], "goals": goals(r)} for r in rows]
    dir_rows    = [{"key": r["direction"],             "won": r["won"], "odds": r["odds"], "edge": r["edge"], "goals": goals(r)} for r in rows]
    method_rows = [{"key": r["method"],                "won": r["won"], "odds": r["odds"], "edge": r["edge"], "goals": goals(r)} for r in rows]
    line_rows   = [{"key": r["line"],                  "won": r["won"], "odds": r["odds"], "edge": r["edge"], "goals": goals(r)} for r in rows]
    league_rows = [{"key": _normalize_league(r["league"]), "won": r["won"], "odds": r["odds"], "edge": r["edge"], "goals": goals(r)} for r in rows
                   if r["league"] not in ("UNKNOWN", "")]

    return jsonify({
        "edge_buckets":      _ou_bucket_aggreg(edge_rows),
        "odds_buckets":      _ou_bucket_aggreg(odds_rows),
        "direction_buckets": _ou_bucket_aggreg(dir_rows),
        "method_buckets":    _ou_bucket_aggreg(method_rows),
        "line_buckets":      _ou_bucket_aggreg(line_rows),
        "league_buckets":    sorted(_ou_bucket_aggreg(league_rows),
                                    key=lambda x: (x["n_eval"] or 0), reverse=True),
    })


@app.route("/api/ou-analysis/matches")
def api_ou_matches() -> Response:
    """
    Return individual OU bet rows for a given dimension/bucket combination.
    Used for drill-down from the OU analysis table.

    @queryparam dim: edge|odds|league|direction|method|line
    @queryparam bucket: the bucket value to filter on
    @return: JSON list of match rows
    @throws: 500 on database error
    """
    dim    = request.args.get("dim", "")
    bucket = request.args.get("bucket", "")

    with _db() as conn:
        raw = conn.execute("""
            SELECT
                'dutch'  AS method,
                CASE WHEN f.target_selection_name LIKE '%nder%' THEN 'Under' ELSE 'Over' END AS direction,
                '2.5'   AS line,
                f.target_odds AS odds,
                f.edge,
                COALESCE(NULLIF(m.competition_code,''), NULLIF(e.tournament_name,''), 'UNKNOWN') AS league,
                e.start_time,
                f.event_name,
                f.target_selection_name AS selection,
                COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) AS home_goals,
                COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals) AS away_goals,
                CASE
                    WHEN COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) IS NULL THEN NULL
                    WHEN f.target_selection_name LIKE '%nder%' AND (COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) + COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals)) < 2.5 THEN 1
                    WHEN f.target_selection_name LIKE '%ver%'  AND (COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) + COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals)) > 2.5 THEN 1
                    ELSE 0
                END AS won
            FROM findings f
            JOIN events e ON e.event_id = f.event_id
            LEFT JOIN nt_results nr             ON nr.event_id    = f.event_id
            LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
            LEFT JOIN fd_matches m           ON m.fd_match_id  = l.fd_match_id
            WHERE f.target_market_name LIKE '%2.5%'
              AND f.target_market_name NOT LIKE '%HUB%'

            UNION ALL

            SELECT
                    'poisson' AS method,
                    CASE WHEN vb.selection_name LIKE '%nder%' THEN 'Under' ELSE 'Over' END AS direction,
                    CASE
                        WHEN vb.market_name LIKE '%1.5%' OR vb.selection_name LIKE '%1.5%' THEN '1.5'
                        WHEN vb.market_name LIKE '%2.5%' OR vb.selection_name LIKE '%2.5%' THEN '2.5'
                        WHEN vb.market_name LIKE '%3.5%' OR vb.selection_name LIKE '%3.5%' THEN '3.5'
                        ELSE 'annen'
                    END AS line,
                    vb.odds, vb.edge,
                    COALESCE(NULLIF(m.competition_code,''), NULLIF(e.tournament_name,''), 'UNKNOWN') AS league,
                    e.start_time,
                    e.event_name,
                    vb.selection_name AS selection,
                    nr.home_goals, nr.away_goals,
                    CASE
                        WHEN nr.home_goals IS NULL THEN NULL
                        WHEN vb.market_name LIKE '%1.5%' OR vb.selection_name LIKE '%1.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<1.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>1.5 THEN 1 ELSE 0 END
                        WHEN vb.market_name LIKE '%2.5%' OR vb.selection_name LIKE '%2.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<2.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>2.5 THEN 1 ELSE 0 END
                        WHEN vb.market_name LIKE '%3.5%' OR vb.selection_name LIKE '%3.5%' THEN
                            CASE WHEN vb.selection_name LIKE '%nder%' AND (nr.home_goals+nr.away_goals)<3.5 THEN 1
                                 WHEN vb.selection_name LIKE '%ver%'  AND (nr.home_goals+nr.away_goals)>3.5 THEN 1 ELSE 0 END
                        ELSE NULL
                    END AS won
                FROM value_bets vb
                JOIN events e ON e.event_id = vb.event_id
                LEFT JOIN nt_results nr          ON nr.event_id   = vb.event_id
                LEFT JOIN nt_event_result_link l ON l.nt_event_id = vb.event_id
                LEFT JOIN fd_matches m           ON m.fd_match_id = l.fd_match_id
                WHERE vb.market_type = 'OU'

        """).fetchall()

    def _key_for(r: dict) -> str:
        if dim == "edge":      return _edge_bucket(r["edge"])
        if dim == "odds":      return _odds_bucket(r["odds"])
        if dim == "league":    return _normalize_league(r["league"])
        if dim == "direction": return r["direction"]
        if dim == "method":    return r["method"]
        if dim == "line":      return r["line"]
        return ""

    result = []
    for r in [dict(r) for r in raw]:
        if _key_for(r) != bucket:
            continue
        hg = r["home_goals"]
        ag = r["away_goals"]
        score = f"{hg}–{ag}" if hg is not None else "–"
        result.append({
            "start_time": r["start_time"],
            "event_name": r["event_name"],
            "selection":  r["selection"],
            "odds":       r["odds"],
            "edge":       round(r["edge"], 4),
            "score":      score,
            "won":        r["won"],
        })

    result.sort(key=lambda x: x["start_time"], reverse=True)
    return jsonify(result)


@app.route("/api/per-league/<competition_code>/markets")
def api_league_markets(competition_code: str) -> Response:
    """
    Return per-market breakdown for a single competition code (findings only).

    @param competition_code: e.g. "PL", "SA", "BL1"
    @return: JSON list with one entry per market type
    @throws: 500 on database error
    """
    with _db() as conn:
        # Finding IDs that belong to this league (fd_match link OR tournament_name fallback)
        aliases = _league_aliases(competition_code)
        placeholders = ",".join(["?"] * len(aliases))
        id_rows = conn.execute(f"""
            SELECT f.id AS finding_id
            FROM findings f
            JOIN events e ON e.event_id = f.event_id
            LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
            LEFT JOIN fd_matches m           ON m.fd_match_id  = l.fd_match_id
            WHERE COALESCE(m.competition_code, e.tournament_name) IN ({placeholders})
        """, aliases).fetchall()
        finding_ids = {r["finding_id"] for r in id_rows}

        bt_rows, _ = run_backtest(conn)
    bt_rows = _dedup_bt_rows(bt_rows)

    market_map: dict[str, dict] = {}
    for row in bt_rows:
        if row.finding_id not in finding_ids or row.won is None:
            continue
        key = _market_key(row.target_market_name, row.target_selection_name)
        entry = market_map.setdefault(key, {"market_type": key, "evaluable": 0, "wins": 0, "roi_sum": 0.0})
        entry["evaluable"] += 1
        entry["roi_sum"] += row.target_odds - 1.0 if row.won else -1.0
        if row.won:
            entry["wins"] += 1

    result = []
    for entry in sorted(market_map.values(), key=lambda x: x["evaluable"], reverse=True):
        ev = entry["evaluable"]
        result.append({
            "market_type": entry["market_type"],
            "evaluable": ev,
            "wins": entry["wins"],
            "hit_rate": round(entry["wins"] / ev, 4) if ev else 0.0,
            "roi": round(entry["roi_sum"] / ev, 4) if ev else 0.0,
            "pl_units": round(entry["roi_sum"], 2),
        })

    return jsonify(result)


@app.route("/api/per-league/<competition_code>/markets/matches")
def api_league_market_matches(competition_code: str) -> Response:
    """
    Return individual findings for a league + market_type combination.

    @param competition_code: e.g. "PL"
    @return: JSON list of match rows
    @throws: 500 on database error
    """
    market_type = request.args.get("type", "")
    with _db() as conn:
        aliases = _league_aliases(competition_code)
        placeholders = ",".join(["?"] * len(aliases))
        id_rows = conn.execute(f"""
            SELECT f.id AS finding_id
            FROM findings f
            JOIN events e ON e.event_id = f.event_id
            LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
            LEFT JOIN fd_matches m           ON m.fd_match_id  = l.fd_match_id
            WHERE COALESCE(m.competition_code, e.tournament_name) IN ({placeholders})
        """, aliases).fetchall()
        finding_ids = {r["finding_id"] for r in id_rows}
        bt_rows, _ = run_backtest(conn)
        vb_rows = _vb_match_rows(conn, market_type, competition_code)
    bt_rows = _dedup_bt_rows(bt_rows)

    seen_keys: set[tuple] = set()
    result = []
    for row in bt_rows:
        if row.finding_id not in finding_ids:
            continue
        if _market_key(row.target_market_name, row.target_selection_name) != market_type:
            continue
        score = f"{row.actual_home}–{row.actual_away}" if row.actual_home >= 0 else "–"
        key = (row.event_name, row.start_time, row.target_selection_name)
        seen_keys.add(key)
        result.append({
            "event_name":  row.event_name,
            "start_time":  row.start_time,
            "selection":   row.target_selection_name,
            "odds":        row.target_odds,
            "edge":        round(row.edge, 4),
            "score":       score,
            "won":         row.won,
        })

    for vb in vb_rows:
        key = (vb["event_name"], vb["start_time"], vb["selection"])
        if key not in seen_keys:
            result.append(vb)
            seen_keys.add(key)

    result.sort(key=lambda x: x["start_time"], reverse=True)
    return jsonify(result)


@app.route("/api/per-market/matches")
def api_market_matches() -> Response:
    """
    Return individual findings for a market type (all leagues combined).

    @return: JSON list of match rows
    @throws: 500 on database error
    """
    market_type = request.args.get("type", "")
    with _db() as conn:
        bt_rows, _ = run_backtest(conn)
        vb_rows = _vb_match_rows(conn, market_type)
        # Build multi-strategy tag map from finding_strategies
        tag_map: dict[int, list[str]] = {}
        for fid, t in conn.execute(
            "SELECT finding_id, strategy_tag FROM finding_strategies"
        ).fetchall():
            tag_map.setdefault(fid, []).append(t)
    bt_rows = _dedup_bt_rows(bt_rows)

    all_strat_tags = {tag for tags in tag_map.values() for tag in tags}
    is_strategy_tag = market_type in all_strat_tags

    seen_keys: set[tuple] = set()
    result = []
    for row in bt_rows:
        if is_strategy_tag:
            if market_type not in tag_map.get(row.finding_id, []):
                continue
        else:
            if _market_key(row.target_market_name, row.target_selection_name) != market_type:
                continue
        score = f"{row.actual_home}\u2013{row.actual_away}" if row.actual_home >= 0 else "\u2013"
        key = (row.event_name, row.start_time, row.target_selection_name)
        seen_keys.add(key)
        result.append({
            "event_name":  row.event_name,
            "start_time":  row.start_time,
            "selection":   row.target_selection_name,
            "odds":        row.target_odds,
            "edge":        round(row.edge, 4),
            "score":       score,
            "won":         row.won,
        })

    for vb in vb_rows:
        key = (vb["event_name"], vb["start_time"], vb["selection"])
        if key not in seen_keys:
            result.append(vb)
            seen_keys.add(key)

    result.sort(key=lambda x: x["start_time"], reverse=True)
    return jsonify(result)


# ── Fase 4 – Bankroll time series ─────────────────────────────────────────────

@app.route("/api/bankroll")
def api_bankroll() -> Response:
    """
    Return flat and Kelly simulated bankroll over time.

    Flat  : starts at 100 units, +1 unit stake per finding (win or lose).
    Kelly : f = edge / (odds - 1), capped at 5% of current bank.
            Starts at 100 units.

    @return: JSON list of {date, flat, kelly}
    @throws: 500 on database error
    """
    with sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True) as conn:
        rows, _ = run_backtest(conn)

    # Filter to evaluable rows only, sorted by start_time
    evaluable = [r for r in rows if r.won is not None]
    evaluable.sort(key=lambda r: r.start_time)

    flat_bank = 100.0
    kelly_bank = 100.0
    series = []

    for row in evaluable:
        # Flat: stake 1 unit
        flat_pnl = row.target_odds - 1.0 if row.won else -1.0
        flat_bank += flat_pnl

        # Kelly: f = edge / (odds - 1), capped 5%
        denom = row.target_odds - 1.0
        if denom > 0:
            f = min(0.05, max(0.0, row.edge / denom))
        else:
            f = 0.0
        kelly_stake = kelly_bank * f
        kelly_pnl = kelly_stake * (row.target_odds - 1.0) if row.won else -kelly_stake
        kelly_bank = max(0.01, kelly_bank + kelly_pnl)

        series.append({
            "date": row.start_time[:10],
            "event": row.event_name,
            "flat": round(flat_bank, 2),
            "kelly": round(kelly_bank, 2),
        })

    return jsonify(series)


# ── Fase 4 – Calibration ──────────────────────────────────────────────────────

@app.route("/api/calibration")
def api_calibration() -> Response:
    """
    Return edge-bucket calibration: expected vs actual hit-rate per bucket.

    Buckets: 2-5%, 5-10%, 10-15%, 15-20%, 20%+

    @return: JSON list of {bucket, expected_hit_rate, actual_hit_rate, n}
    @throws: 500 on database error
    """
    BUCKETS = [
        ("2-5%",   0.02, 0.05),
        ("5-10%",  0.05, 0.10),
        ("10-15%", 0.10, 0.15),
        ("15-20%", 0.15, 0.20),
        ("20%+",   0.20, float("inf")),
    ]

    with sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True) as conn:
        rows, _ = run_backtest(conn)

    evaluable = [r for r in rows if r.won is not None]

    result = []
    for label, lo, hi in BUCKETS:
        bucket_rows = [r for r in evaluable if lo <= r.edge < hi]
        n = len(bucket_rows)
        if n == 0:
            result.append({"bucket": label, "expected_hit_rate": 0.0,
                           "actual_hit_rate": 0.0, "n": 0})
            continue
        # Expected hit-rate: 1/odds per row (implied by bookmaker probability)
        expected = sum(1.0 / r.target_odds for r in bucket_rows) / n
        actual = sum(1 for r in bucket_rows if r.won) / n
        result.append({
            "bucket": label,
            "expected_hit_rate": round(expected, 4),
            "actual_hit_rate": round(actual, 4),
            "n": n,
        })

    return jsonify(result)


# ── Fase 5 – Upcoming ─────────────────────────────────────────────────────────

@app.route("/api/upcoming")
def api_upcoming() -> Response:
    """
    Return findings and value bets for the next 48 hours.

    With ?history=1, also includes the last 7 days with result data
    (home_goals, away_goals, result_status, won).

    @return: JSON list sorted by start_time then edge desc
    @throws: 500 on database error
    """
    show_history = request.args.get("history") == "1"
    cutoff   = (_now_utc() + timedelta(hours=48)).isoformat()
    lookback = (
        (_now_utc() - timedelta(days=7)).isoformat()
        if show_history
        else _now_utc().isoformat()
    )

    with _db() as conn:
        findings = conn.execute("""
            SELECT
                MIN(f.id)                   AS id,
                'finding'                   AS type,
                f.event_id,
                f.event_name,
                f.start_time,
                f.target_market_name        AS market_name,
                f.target_selection_name     AS selection_name,
                MAX(f.target_odds)          AS odds_original,
                COALESCE(
                    (SELECT oh.odds
                     FROM odds_history oh
                     WHERE oh.event_id = f.event_id
                       AND oh.selection_name = f.target_selection_name
                       AND oh.fetched_at < f.start_time
                     ORDER BY oh.fetched_at DESC LIMIT 1),
                    MAX(f.target_odds)
                )                           AS odds,
                MAX(f.edge)                 AS edge,
                MAX(f.edge_negbin)          AS edge_negbin,
                MAX(f.k_negbin)             AS k_negbin,
                NULL                        AS classification,
                mp.lambda_home,
                mp.lambda_away,
                nr.home_goals,
                nr.away_goals,
                nr.raw_status               AS result_status,
                COALESCE(f.model_family, '') AS model_family,
                (SELECT GROUP_CONCAT(fs.strategy_tag, ', ')
                 FROM finding_strategies fs
                 WHERE fs.strategy_tag IN ('OU_P_2.8_4.0_E15', 'U25_POISSON_V2_1')
                   AND EXISTS (
                       SELECT 1 FROM findings f2
                       WHERE f2.id = fs.finding_id
                         AND f2.event_id = f.event_id
                         AND f2.target_selection_name = f.target_selection_name
                         AND f2.target_market_name = f.target_market_name
                   ))                        AS matched_tags
            FROM findings f
            LEFT JOIN model_predictions mp
                   ON mp.event_id = f.event_id
                  AND mp.id = (
                        SELECT id FROM model_predictions mp2
                        WHERE mp2.event_id = f.event_id
                        ORDER BY predicted_at DESC LIMIT 1
                      )
            LEFT JOIN nt_results nr ON nr.event_id = f.event_id
            WHERE f.start_time >= ?
              AND f.start_time <= ?
              AND f.target_market_name NOT LIKE '%HUB%'
              AND (
                -- Strategy tags OU_P_2.8_4.0_E15 or U25_POISSON_V2_1
                EXISTS (
                    SELECT 1 FROM finding_strategies fs
                    WHERE fs.finding_id = f.id
                      AND fs.strategy_tag IN ('OU_P_2.8_4.0_E15', 'U25_POISSON_V2_1')
                )
                -- OU3.5 market
                OR f.target_market_name LIKE '%3.5%'
                -- OU odds >= 3.0 (buckets: 3-4 and 4+), any positive edge
                OR (
                    f.edge > 0
                    AND f.target_odds >= 3.0
                    AND (
                        f.target_market_name LIKE '%Over/Under%'
                        OR f.target_market_name LIKE '%2.5%'
                        OR f.target_market_name = 'OU'
                    )
                )
              )
            GROUP BY f.event_id, f.target_selection_name, f.target_market_name
            ORDER BY f.start_time, MAX(f.edge) DESC
        """, [lookback, cutoff]).fetchall()

        vbets = conn.execute("""
            SELECT
                vb.id               AS id,
                'value_bet'         AS type,
                vb.event_id,
                vb.event_name,
                e.start_time,
                vb.market_name,
                vb.market_type,
                vb.selection_name,
                COALESCE(
                    (SELECT oh.odds
                     FROM odds_history oh
                     WHERE oh.event_id = vb.event_id
                       AND oh.selection_name = vb.selection_name
                       AND oh.fetched_at < e.start_time
                     ORDER BY oh.fetched_at DESC LIMIT 1),
                    vb.odds
                )                   AS odds,
                vb.odds             AS odds_original,
                vb.edge,
                vb.classification,
                vb.model_tag,
                vb.lambda_home,
                vb.lambda_away,
                e.tournament_name,
                f.competition_code,
                nr.home_goals,
                nr.away_goals,
                nr.raw_status       AS result_status
            FROM value_bets vb
            JOIN events e ON e.event_id = vb.event_id
            LEFT JOIN nt_event_result_link l ON e.event_id = l.nt_event_id
            LEFT JOIN fd_matches f ON l.fd_match_id = f.fd_match_id
            LEFT JOIN nt_results nr ON nr.event_id = vb.event_id
            WHERE e.start_time >= ?
              AND e.start_time <= ?
              AND (
                -- CS_1_2: correct score 1-2 with odds > 10 and edge > 8%
                (vb.market_type = 'CS' AND vb.selection_name = '1-2'
                 AND vb.odds > 10.0 AND vb.edge > 0.08)
                -- OU3.5 market
                OR (
                    vb.market_type = 'OU'
                    AND (vb.market_name LIKE '%3.5%' OR vb.selection_name LIKE '%3.5%')
                )
                -- OU odds >= 3.0 (buckets: 3-4 and 4+), any positive edge
                OR (
                    vb.market_type = 'OU'
                    AND vb.edge > 0
                    AND vb.odds >= 3.0
                )
              )
            ORDER BY e.start_time, vb.edge DESC
        """, [lookback, cutoff]).fetchall()

    combined = [dict(r) for r in findings] + [dict(r) for r in vbets]

    for row in combined:
        if row["home_goals"] is not None and row["away_goals"] is not None:
            row["won"] = _infer_win(
                row["market_name"] or "",
                row["selection_name"] or "",
                row["event_name"] or "",
                row["home_goals"],
                row["away_goals"],
            )
        else:
            row["won"] = None
        row["model_score"] = _cs_model_score(row) or _1x2_model_score(row)

        # Compute source label – why this bet appears in Upcoming
        sources = []
        if row.get("type") == "finding":
            tags  = (row.get("matched_tags") or "").strip()
            mname = row.get("market_name") or ""
            odds_orig = float(row.get("odds_original") or 0)
            if tags:
                sources.append(f"Strategi: {tags}")
            if "3.5" in mname:
                sources.append("OU3.5")
            elif ("Over/Under" in mname or "2.5" in mname) and odds_orig >= 3.0:
                sources.append("OU odds≥3.0")
        else:  # value_bet
            mtype     = row.get("market_type") or ""
            mname     = row.get("market_name") or ""
            sel       = row.get("selection_name") or ""
            odds_orig = float(row.get("odds_original") or 0)
            if mtype == "CS" and sel == "1-2":
                sources.append("CS 1-2")
            elif mtype == "OU" and ("3.5" in mname or "3.5" in sel):
                sources.append("OU3.5")
            elif mtype == "OU" and odds_orig >= 3.0:
                sources.append("OU odds≥3.0")
        row["source"] = " | ".join(sources)

    combined.sort(key=lambda x: (x["start_time"], -(x["edge"] or 0)))
    return jsonify(combined)


# ── Fase 6 – Odds history ─────────────────────────────────────────────────────

@app.route("/api/odds-history/<event_id>")
def api_odds_history(event_id: str) -> Response:
    """
    Return odds movement history for a single event.

    @param event_id: NT event ID string
    @return: JSON list of {market_name, selection_name, fetched_at, odds}
    @throws: 500 on database error
    """
    with _db() as conn:
        rows = conn.execute("""
            SELECT market_name, selection_name, fetched_at, odds, bookie_prob
            FROM odds_history
            WHERE event_id = ?
            ORDER BY selection_name, fetched_at
        """, [event_id]).fetchall()

    return jsonify([dict(r) for r in rows])


# ── Fase 6 – CLV ─────────────────────────────────────────────────────────────

@app.route("/api/clv")
def api_clv() -> Response:
    """
    Return Closing Line Value data from the value_bets_clv view.

    Only rows with a non-null closing_odds are returned.

    @return: JSON list of CLV rows sorted by start_time desc
    @throws: 500 on database error
    """
    with _db() as conn:
        rows = conn.execute("""
            SELECT
                value_bet_id,
                event_id,
                event_name,
                market_type,
                selection_name,
                model_pick_odds,
                closing_odds,
                clv,
                edge,
                analysis_time,
                start_time
            FROM value_bets_clv
            WHERE closing_odds IS NOT NULL
            ORDER BY start_time DESC
            LIMIT 500
        """).fetchall()

    return jsonify([dict(r) for r in rows])


# ── Entry point ───────────────────────────────────────────────────────────────

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dutching dashboard")
    parser.add_argument(
        "--db", default="dutching.db",
        help="Path to dutching.db (default: dutching.db)",
    )
    parser.add_argument(
        "--port", type=int, default=5001,
        help="Port to listen on (default: 5001)",
    )
    parser.add_argument(
        "--host", default="127.0.0.1",
        help="Host to bind to (default: 127.0.0.1)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()

    # Resolve DB path relative to CWD or absolute
    _DB_PATH = os.path.abspath(args.db)
    if not os.path.exists(_DB_PATH):
        print(f"[ERROR] Database not found: {_DB_PATH}", file=sys.stderr)
        sys.exit(1)

    print(f"[dutching-dashboard] DB: {_DB_PATH}")
    print(f"[dutching-dashboard] Listening on http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False)
