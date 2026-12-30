"""
Backtest dutching findings against actual match results.

For each finding with a linked FINISHED fd_match, we determine whether the
target selection WON, and compute realized ROI vs expected ROI.

Win-condition inference
-----------------------
We re-derive the win/loss outcome purely from the stored finding fields:

  target_market_name + target_selection_name → rule type
  event_name                                 → home / away team names (for RESULT_OU)
  actual home_goals / away_goals             → from fd_matches (via link)

Rules:
  OU
    "under 2.5"  → h + a <= 2
    "over 2.5"   → h + a > 2

  BTTS
    "ja" / "yes" → h > 0 and a > 0
    "nei" / "no" → h == 0 or a == 0

  RESULT_OU
    "uavgjort" + "under 2.5" → h == a and h + a <= 2
    "uavgjort" + "over 2.5"  → (never occurs — Rule3.1 not in spec)
    {team} + "under 2.5"     → correct result + h + a <= 2
    {team} + "over 2.5"      → correct result + h + a > 2
    (team is matched against event home/away name to determine H or A result)

Workflow (to run a real backtest after games are played):
  # Step 1 – Refresh FD statuses + scores
  python scripts/sync_results.py \\
      --competition PL SA FL1 BL1 PD ELC PPL CL \\
      --date-from YYYY-MM-DD --date-to YYYY-MM-DD
  # DATABASE_URL must point to PostgreSQL before running either command.

  # Step 2 – Run backtest
  python scripts/backtest.py --date YYYY-MM-DD

Usage as a module:
  from backtest import run_backtest, BacktestRow
  rows = run_backtest(conn, date_from="2026-03-07", date_to="2026-03-07")
"""
from __future__ import annotations

import re
import psycopg
from dataclasses import dataclass, field
from datetime import date, timedelta


# ── Win-condition inference ────────────────────────────────────────────────────

def _infer_win(
    target_market_name: str,
    target_selection_name: str,
    event_name: str,
    home_goals: int,
    away_goals: int,
) -> bool | None:
    """
    Return True if the target selection won, False if it lost,
    None if we cannot determine it (unknown market/selection combination).
    """
    h, a = home_goals, away_goals
    sel = target_selection_name.strip().lower()
    mkt = target_market_name.strip().lower()

    # ── BTTS ─────────────────────────────────────────────────────────────────
    if sel in ("ja", "yes", "btts yes"):
        return h > 0 and a > 0
    if sel in ("nei", "no", "btts no"):
        return h == 0 or a == 0

    # ── Determine OU half ─────────────────────────────────────────────────────
    ou_match = re.search(r'(over|under)\s+([\d]+[,.]\d+)', sel)
    if ou_match:
        direction = ou_match.group(1)
        threshold = float(ou_match.group(2).replace(',', '.'))
        total = h + a
        ou_win = total > threshold if direction == 'over' else total < threshold
    else:
        return None

    # ── Pure OU market ────────────────────────────────────────────────────────
    if "hub" not in mkt:
        return ou_win

    # ── RESULT_OU market ─────────────────────────────────────────────────────
    if "uavgjort" in sel or "draw" in sel:
        return (h == a) and ou_win

    # Identify home/away team from the selection name.
    # Selection name is e.g. "Barcelona og Over 2.5 mål" or
    #   "Barcelona And Over 2.5 Goals"
    sep = " og " if " og " in sel else " and "
    if sep not in sel:
        return None

    team_part = target_selection_name[:target_selection_name.lower().index(sep)].strip().lower()

    # Parse event_name "Home - Away"
    parts = event_name.split(" - ", 1)
    if len(parts) != 2:
        return None
    home_team = parts[0].strip().lower()
    away_team = parts[1].strip().lower()

    if team_part in home_team or home_team in team_part:
        result_win = h > a
    elif team_part in away_team or away_team in team_part:
        result_win = a > h
    else:
        # Fuzzy fallback: pick the team with more overlap
        def _overlap(a_str: str, b_str: str) -> int:
            return sum(1 for w in a_str.split() if w in b_str.split())

        if _overlap(team_part, home_team) >= _overlap(team_part, away_team):
            result_win = h > a
        else:
            result_win = a > h

    return result_win and ou_win


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class BacktestRow:
    finding_id:           int
    event_name:           str
    start_time:           str
    target_market_name:   str
    target_selection_name: str
    target_odds:          float
    o_cover:              float
    edge:                 float
    fd_match_id:          int
    match_method:         str
    match_confidence:     float
    actual_home:          int
    actual_away:          int
    status:               str          # "FINISHED", "SCHEDULED", …
    won:                  bool | None  # None = unknown / not FINISHED
    model_family:         str = ""    # "OU_DUTCH" | "RESULT_OU_DUTCH" | "BTTS_DUTCH"
    ou_line:              str = ""    # "1.5" | "2.5" | "3.5"


@dataclass
class BacktestSummary:
    total:          int = 0
    evaluable:      int = 0   # FINISHED and inferred
    wins:           int = 0
    losses:         int = 0
    unknowns:       int = 0   # could not infer
    not_finished:   int = 0
    # Metrics (only for evaluable rows)
    mean_edge:      float = 0.0
    hit_rate:       float = 0.0
    # Simplified ROI: each finding staked 1 unit on target
    # Win pays target_odds, loss pays 0
    theoretical_roi: float = 0.0  # based on edge
    actual_roi:      float = 0.0  # based on outcomes
    by_market:       dict = field(default_factory=dict)


# ── Core query ────────────────────────────────────────────────────────────────

_SQL = """
SELECT
    f.id,
    f.event_id,
    f.event_name,
    f.start_time,
    f.target_market_name,
    f.target_selection_name,
    f.target_odds,
    f.o_cover,
    f.edge,
    COALESCE(f.model_family, '')  AS model_family,
    COALESCE(f.ou_line, '')       AS ou_line,
    l.fd_match_id,
    l.match_method,
    l.match_confidence,
    COALESCE(m.status, CASE WHEN nr.event_id IS NOT NULL THEN 'FINISHED' END) AS status,
    COALESCE(CASE WHEN m.status='FINISHED' THEN m.home_goals END, nr.home_goals) AS home_goals,
    COALESCE(CASE WHEN m.status='FINISHED' THEN m.away_goals END, nr.away_goals) AS away_goals
FROM findings f
LEFT JOIN nt_event_result_link l ON l.nt_event_id = f.event_id
LEFT JOIN fd_matches m ON m.fd_match_id = l.fd_match_id
LEFT JOIN nt_results nr ON nr.event_id = f.event_id
WHERE 1=1
"""


def run_backtest(
    conn: psycopg.Connection,
    date_from: str | None = None,
    date_to:   str | None = None,
    market_type: str | None = None,
    model_family: str | None = None,
) -> tuple[list[BacktestRow], BacktestSummary]:
    """
    Evaluate all findings that have a linked fd_match (any status).

    Parameters
    ----------
    date_from / date_to : optional ISO date strings "YYYY-MM-DD" to filter
                          by event start_time.
    market_type         : optional filter, e.g. "OU", "BTTS", "RESULT_OU"
                          (matched against target_market_name).
    model_family        : optional filter, e.g. "OU_DUTCH", "BTTS_DUTCH",
                          "RESULT_OU_DUTCH" (matched against model_family column).

    Returns
    -------
    (rows, summary)
    """
    sql = _SQL
    params: list = []

    if date_from:
        sql += " AND f.start_time >= ?"
        params.append(date_from)
    if date_to:
        # Include full day
        next_day = (date.fromisoformat(date_to) + timedelta(days=1)).isoformat()
        sql += " AND f.start_time < ?"
        params.append(next_day)
    if market_type:
        sql += " AND UPPER(f.target_market_name) LIKE ?"
        params.append(f"%{market_type.upper()}%")
    if model_family:
        sql += " AND COALESCE(f.model_family, '') = ?"
        params.append(model_family)

    sql += " ORDER BY f.start_time, f.id"

    cur = conn.execute(sql, params)
    col_names = [d[0] for d in cur.description]

    rows: list[BacktestRow] = []
    summary = BacktestSummary()

    for raw in cur.fetchall():
        rd = dict(zip(col_names, raw))

        h = rd["home_goals"]
        a = rd["away_goals"]
        status = rd["status"] or "UNKNOWN"

        won: bool | None
        if status == "FINISHED" and h is not None and a is not None:
            won = _infer_win(
                rd["target_market_name"],
                rd["target_selection_name"],
                rd["event_name"],
                h, a,
            )
        else:
            won = None

        row = BacktestRow(
            finding_id=rd["id"],
            event_name=rd["event_name"],
            start_time=rd["start_time"],
            target_market_name=rd["target_market_name"],
            target_selection_name=rd["target_selection_name"],
            target_odds=rd["target_odds"],
            o_cover=rd["o_cover"],
            edge=rd["edge"],
            fd_match_id=rd["fd_match_id"],
            match_method=rd["match_method"],
            match_confidence=rd["match_confidence"],
            actual_home=h if h is not None else -1,
            actual_away=a if a is not None else -1,
            status=status,
            won=won,
            model_family=rd.get("model_family", ""),
            ou_line=rd.get("ou_line", ""),
        )
        rows.append(row)

        summary.total += 1
        mkt_key = _market_key(rd["target_market_name"], rd.get("target_selection_name", ""))
        summary.by_market.setdefault(
            mkt_key, {"total": 0, "wins": 0, "losses": 0, "roi": 0.0}
        )
        summary.by_market[mkt_key]["total"] += 1

        if status != "FINISHED":
            summary.not_finished += 1
            continue

        if won is None:
            summary.unknowns += 1
            continue

        summary.evaluable += 1
        pnl = row.target_odds - 1.0 if won else -1.0
        summary.actual_roi += pnl

        if won:
            summary.wins += 1
            summary.by_market[mkt_key]["wins"] += 1
            summary.by_market[mkt_key]["roi"] += row.target_odds - 1.0
        else:
            summary.losses += 1
            summary.by_market[mkt_key]["roi"] -= 1.0

    if summary.evaluable > 0:
        summary.hit_rate = summary.wins / summary.evaluable
        summary.actual_roi /= summary.evaluable
        summary.mean_edge = (
            sum(r.edge for r in rows if r.won is not None) / summary.evaluable
        )
        summary.theoretical_roi = summary.mean_edge  # edge ≈ expected ROI per unit

    return rows, summary


def _market_key(market_name: str, selection_name: str = "") -> str:
    mn = market_name.lower()
    if "hub" in mn:
        return "HUB/RESULT_OU"
    if "begge lag" in mn or "btts" in mn:
        return "BTTS"
    # OU: market name must indicate OU — raw "ou", or contains "over/under"/"over"
    # Do NOT use selection_name text to determine market type (team names like
    # "Sunderland" or "Blackburn Rovers" contain "under"/"over" as substrings)
    is_ou = mn == "ou" or "over/under" in mn or "over" in mn
    if is_ou:
        m = re.search(r'[\d]+[,.]\d+', selection_name)
        if m:
            threshold = m.group(0).replace(',', '.')
            return f"OU{threshold}"
        return "OU"
    return market_name[:20]
