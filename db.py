"""
SQLite persistence layer (optional – activated via --save-db flag).

Schema
------
events       – one row per event
markets      – one row per market per event
selections   – one row per selection per market
findings     – one row per dutching opportunity detected

Usage
-----
    from db import init_db, save_event, save_finding, db_connection

    with db_connection("dutching.db") as conn:
        init_db(conn)
        save_event(conn, event)
        save_finding(conn, finding)
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator

from models import Event, Market, Selection, Finding


# ── Schema ───────────────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS events (
    event_id         TEXT PRIMARY KEY,
    event_name       TEXT NOT NULL,
    start_time       TEXT NOT NULL,
    fetched_at       TEXT NOT NULL,
    tournament_id    TEXT NOT NULL DEFAULT '',
    tournament_name  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS markets (
    market_id        TEXT PRIMARY KEY,
    event_id         TEXT NOT NULL REFERENCES events(event_id),
    market_name      TEXT NOT NULL,
    market_type_key  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS selections (
    selection_id     TEXT PRIMARY KEY,
    market_id        TEXT NOT NULL REFERENCES markets(market_id),
    selection_name   TEXT NOT NULL,
    selection_value  TEXT NOT NULL DEFAULT '',
    odds_raw         TEXT NOT NULL,
    odds             REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS findings (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id                TEXT NOT NULL,
    event_name              TEXT NOT NULL,
    start_time              TEXT NOT NULL,
    target_market_name      TEXT NOT NULL,
    target_selection_name   TEXT NOT NULL,
    target_odds             REAL NOT NULL,
    cover_selections_json   TEXT NOT NULL,
    o_cover                 REAL NOT NULL,
    edge                    REAL NOT NULL,
    found_at                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS finding_strategies (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id   INTEGER NOT NULL REFERENCES findings(id),
    strategy_tag TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    UNIQUE(finding_id, strategy_tag)
);

CREATE INDEX IF NOT EXISTS idx_finding_strategies_finding
    ON finding_strategies(finding_id);

CREATE INDEX IF NOT EXISTS idx_finding_strategies_tag
    ON finding_strategies(strategy_tag);

CREATE TABLE IF NOT EXISTS fd_matches (
    fd_match_id      INTEGER PRIMARY KEY,
    competition_code TEXT NOT NULL,
    utc_date         TEXT NOT NULL,
    status           TEXT NOT NULL,
    home_name        TEXT NOT NULL,
    away_name        TEXT NOT NULL,
    home_goals       INTEGER,
    away_goals       INTEGER,
    season_start     TEXT,
    season_end       TEXT,
    last_updated     TEXT,
    fetched_at       TEXT NOT NULL,
    provider         TEXT NOT NULL DEFAULT 'fd'
);

CREATE INDEX IF NOT EXISTS idx_fd_comp_date
    ON fd_matches(competition_code, utc_date);

CREATE INDEX IF NOT EXISTS idx_fd_teams_date
    ON fd_matches(home_name, away_name, utc_date);

CREATE TABLE IF NOT EXISTS nt_event_result_link (
    nt_event_id      TEXT PRIMARY KEY
                         REFERENCES events(event_id),
    fd_match_id      INTEGER NOT NULL
                         REFERENCES fd_matches(fd_match_id),
    match_confidence REAL NOT NULL,
    match_method     TEXT NOT NULL,
    linked_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS odds_history (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       TEXT NOT NULL,
    market_id      TEXT NOT NULL,
    selection_id   TEXT NOT NULL,
    market_name    TEXT NOT NULL,
    selection_name TEXT NOT NULL,
    odds           REAL NOT NULL,
    bookie_prob    REAL NOT NULL,
    fetched_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_odds_history_event
    ON odds_history(event_id, fetched_at);

CREATE TABLE IF NOT EXISTS model_predictions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id         TEXT NOT NULL,
    model_version    TEXT NOT NULL,
    lambda_home      REAL NOT NULL,
    lambda_away      REAL NOT NULL,
    home_win_prob    REAL NOT NULL,
    draw_prob        REAL NOT NULL,
    away_win_prob    REAL NOT NULL,
    entropy          REAL NOT NULL,
    dominance_index  REAL NOT NULL,
    goal_volatility  REAL NOT NULL,
    predicted_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_model_predictions_event
    ON model_predictions(event_id, predicted_at);

CREATE TABLE IF NOT EXISTS value_bets (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       TEXT NOT NULL,
    event_name     TEXT NOT NULL,
    market_name    TEXT NOT NULL,
    market_type    TEXT NOT NULL,
    selection_name TEXT NOT NULL,
    odds           REAL NOT NULL,
    bookie_prob    REAL NOT NULL,
    model_prob     REAL NOT NULL,
    fair_odds      REAL NOT NULL,
    edge           REAL NOT NULL,
    lambda_home    REAL NOT NULL,
    lambda_away    REAL NOT NULL,
    model_version  TEXT NOT NULL,
    analysis_time  TEXT NOT NULL,
    classification TEXT NOT NULL DEFAULT '',
    bet_score      REAL NOT NULL DEFAULT 0,
    loss_dc        REAL,
    entropy        REAL
);

CREATE INDEX IF NOT EXISTS idx_value_bets_event
    ON value_bets(event_id, analysis_time);

CREATE TABLE IF NOT EXISTS nt_results (
    event_id    TEXT PRIMARY KEY REFERENCES events(event_id),
    home_goals  INTEGER NOT NULL,
    away_goals  INTEGER NOT NULL,
    raw_status  TEXT NOT NULL DEFAULT 'ended',
    fetched_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nt_live_id_cache (
    event_id      TEXT PRIMARY KEY REFERENCES events(event_id),
    live_event_id TEXT NOT NULL,
    matched_at    TEXT NOT NULL
);

-- ── CLV view ──────────────────────────────────────────────────────────────────
-- For each value-bet row, find the latest bookmaker odds recorded in
-- odds_history BEFORE the event's start_time (the "closing line").
-- clv = (model_pick_odds / closing_odds) - 1
--   positive → we got a better price than the market closed at (good)
--   negative → the market moved against us

-- Drop and recreate views so schema changes are always applied on init_db.
DROP VIEW IF EXISTS value_bets_results;
DROP VIEW IF EXISTS value_bets_clv;

CREATE VIEW value_bets_clv AS
SELECT
    vb.id              AS value_bet_id,
    vb.event_id,
    vb.event_name,
    vb.market_name,
    vb.market_type,
    vb.selection_name,
    vb.odds            AS model_pick_odds,
    vb.model_prob,
    vb.fair_odds,
    vb.edge,
    vb.lambda_home,
    vb.lambda_away,
    vb.model_version,
    vb.analysis_time,
    e.start_time,
    cl.odds            AS closing_odds,
    CASE
        WHEN cl.odds IS NOT NULL AND cl.odds > 0
        THEN (vb.odds / cl.odds) - 1
        ELSE NULL
    END                AS clv
FROM value_bets vb
JOIN events e
    ON e.event_id = vb.event_id
LEFT JOIN odds_history cl
    ON cl.id = (
        -- Closing line: the single latest odds snapshot before kickoff.
        -- Joining on the primary key guarantees exactly one row per value bet,
        -- even when multiple odds_history rows share the same fetched_at.
        SELECT oh2.id
        FROM   odds_history oh2
        WHERE  oh2.event_id       = vb.event_id
          AND  oh2.selection_name = vb.selection_name
          AND  oh2.fetched_at     < e.start_time
        ORDER  BY oh2.fetched_at DESC
        LIMIT  1
    );

-- ── Results view ──────────────────────────────────────────────────────────────
-- Joins value_bets_clv with actual match results.
-- Priority: nt_results (direct NT API score) > fd_matches (via link table).
--
-- won  : 1 = selection settled correctly, 0 = lost, NULL = no result yet
-- profit: (odds - 1) for wins, -1 for losses, NULL while unsettled
--
-- 1X2 resolution uses the event_name "Home - Away" split to identify the home
-- selection.  "Uavgjort" / "Draw" / "X" identify the draw selection.
-- CS resolution parses the "H-A" score string from selection_name.

CREATE VIEW value_bets_results AS
SELECT
    w.value_bet_id,
    w.event_id,
    w.event_name,
    w.market_name,
    w.market_type,
    w.selection_name,
    w.model_pick_odds,
    w.closing_odds,
    w.clv,
    w.model_prob,
    w.fair_odds,
    w.edge,
    w.lambda_home,
    w.lambda_away,
    w.model_version,
    w.analysis_time,
    w.start_time,
    w.home_goals,
    w.away_goals,
    w.status,
    w.won,
    CASE
        WHEN w.home_goals IS NULL        THEN NULL   -- no result linked yet
        WHEN w.status != 'FINISHED'      THEN NULL   -- match not settled
        WHEN w.won = 1                   THEN w.model_pick_odds - 1.0
        WHEN w.won = 0                   THEN -1.0
        ELSE NULL
    END AS profit
FROM (
    SELECT
        clv.value_bet_id,
        clv.event_id,
        clv.event_name,
        clv.market_name,
        clv.market_type,
        clv.selection_name,
        clv.model_pick_odds,
        clv.closing_odds,
        clv.clv,
        clv.model_prob,
        clv.fair_odds,
        clv.edge,
        clv.lambda_home,
        clv.lambda_away,
        clv.model_version,
        clv.analysis_time,
        clv.start_time,
        -- nt_results takes priority; fall back to fd_matches
        COALESCE(nr.home_goals, mr.home_goals) AS home_goals,
        COALESCE(nr.away_goals, mr.away_goals) AS away_goals,
        CASE
            WHEN nr.event_id  IS NOT NULL THEN 'FINISHED'
            ELSE mr.status
        END AS status,
        CASE
            -- No result available yet
            WHEN COALESCE(nr.home_goals, mr.home_goals) IS NULL
                THEN NULL

            -- ── 1X2 ──────────────────────────────────────────────────────────
            -- Draw: "Uavgjort" (NO), "Draw", or lone "X"
            WHEN clv.market_type = '1X2'
             AND (   LOWER(clv.selection_name) LIKE '%avgjort%'
                  OR LOWER(clv.selection_name) = 'draw'
                  OR clv.selection_name        = 'X')
                THEN CASE WHEN COALESCE(nr.home_goals, mr.home_goals) = COALESCE(nr.away_goals, mr.away_goals) THEN 1 ELSE 0 END

            -- Home win: selection_name matches the home-team part of event_name
            WHEN clv.market_type = '1X2'
             AND LOWER(clv.selection_name) = LOWER(
                   CASE WHEN INSTR(clv.event_name, ' - ') > 0
                        THEN SUBSTR(clv.event_name, 1, INSTR(clv.event_name, ' - ') - 1)
                        ELSE '' END)
                THEN CASE WHEN COALESCE(nr.home_goals, mr.home_goals) > COALESCE(nr.away_goals, mr.away_goals) THEN 1 ELSE 0 END

            -- Away win: any remaining 1X2 selection
            WHEN clv.market_type = '1X2'
                THEN CASE WHEN COALESCE(nr.home_goals, mr.home_goals) < COALESCE(nr.away_goals, mr.away_goals) THEN 1 ELSE 0 END

            -- ── Over / Under ─────────────────────────────────────────────────
            WHEN clv.market_type = 'OU'
             AND LOWER(clv.selection_name) LIKE '%over%'
                THEN CASE
                    WHEN (COALESCE(nr.home_goals, mr.home_goals) + COALESCE(nr.away_goals, mr.away_goals))
                         > CAST(REPLACE(TRIM(SUBSTR(LOWER(clv.selection_name),
                               INSTR(LOWER(clv.selection_name), 'over ') + 5)), ',', '.') AS REAL)
                    THEN 1 ELSE 0 END

            WHEN clv.market_type = 'OU'
             AND LOWER(clv.selection_name) LIKE '%under%'
                THEN CASE
                    WHEN (COALESCE(nr.home_goals, mr.home_goals) + COALESCE(nr.away_goals, mr.away_goals))
                         < CAST(REPLACE(TRIM(SUBSTR(LOWER(clv.selection_name),
                               INSTR(LOWER(clv.selection_name), 'under ') + 6)), ',', '.') AS REAL)
                    THEN 1 ELSE 0 END

            -- ── BTTS ─────────────────────────────────────────────────────────
            WHEN clv.market_type = 'BTTS'
             AND LOWER(clv.selection_name) IN ('ja', 'yes')
                THEN CASE WHEN COALESCE(nr.home_goals, mr.home_goals) > 0 AND COALESCE(nr.away_goals, mr.away_goals) > 0 THEN 1 ELSE 0 END

            WHEN clv.market_type = 'BTTS'
             AND LOWER(clv.selection_name) IN ('nei', 'no')
                THEN CASE WHEN COALESCE(nr.home_goals, mr.home_goals) = 0 OR COALESCE(nr.away_goals, mr.away_goals) = 0 THEN 1 ELSE 0 END

            -- ── Correct Score ─────────────────────────────────────────────────
            WHEN clv.market_type = 'CS'
             AND INSTR(clv.selection_name, '-') > 0
                THEN CASE
                    WHEN CAST(TRIM(SUBSTR(clv.selection_name, 1,
                                  INSTR(clv.selection_name, '-') - 1)) AS INTEGER) = COALESCE(nr.home_goals, mr.home_goals)
                     AND CAST(TRIM(SUBSTR(clv.selection_name,
                                  INSTR(clv.selection_name, '-') + 1))  AS INTEGER) = COALESCE(nr.away_goals, mr.away_goals)
                    THEN 1 ELSE 0 END

            ELSE NULL
        END AS won
    FROM value_bets_clv clv
    LEFT JOIN nt_results            nr   ON nr.event_id     = clv.event_id
    LEFT JOIN nt_event_result_link  link ON link.nt_event_id = clv.event_id
    LEFT JOIN fd_matches            mr   ON mr.fd_match_id   = link.fd_match_id
) w;
"""


# ── Connection helper ─────────────────────────────────────────────────────────

@contextmanager
def db_connection(db_path: str) -> Generator[sqlite3.Connection, None, None]:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    try:
        yield conn
    finally:
        conn.close()


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(_DDL)
    _migrate_value_bets(conn)
    _migrate_value_bets_dedup(conn)
    _migrate_odds_history(conn)
    _migrate_fd_matches(conn)
    _migrate_events_utc(conn)
    _migrate_purge_unknown_odds_history(conn)
    _migrate_events_tournament(conn)
    _migrate_findings_dedup(conn)
    _migrate_findings_model_fields(conn)
    _migrate_value_bets_model_family(conn)
    _migrate_findings_model_tag(conn)
    _migrate_findings_lambda(conn)
    _migrate_finding_strategies(conn)
    _migrate_findings_negbin(conn)
    conn.commit()


def _migrate_findings_model_tag(conn: sqlite3.Connection) -> None:
    """Add model_tag column to findings and backfill OU_P_2.8_4.0_E15 strategy tag.

    Only fills rows with an empty model_tag so that explicitly set tags
    (e.g. 'U25_POISSON_VALUE', 'U25_POISSON_V2_1') are never overwritten.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    if "model_tag" not in existing:
        conn.execute("ALTER TABLE findings ADD COLUMN model_tag TEXT NOT NULL DEFAULT ''")
    conn.execute("""
        UPDATE findings
        SET model_tag = 'OU_P_2.8_4.0_E15'
        WHERE model_family = 'OU_DUTCH'
          AND target_odds >= 2.8
          AND target_odds <  4.0
          AND edge        >= 0.15
          AND model_tag   = ''
    """)


def _migrate_findings_lambda(conn: sqlite3.Connection) -> None:
    """Add lambda_home and lambda_away columns to findings for metadata logging."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    for col in ("lambda_home", "lambda_away"):
        if col not in existing:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {col} REAL")


def _migrate_findings_negbin(conn: sqlite3.Connection) -> None:
    """Add NegBin advisory columns to findings."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    for col in ("lambda_negbin_h", "lambda_negbin_a", "k_negbin", "edge_negbin"):
        if col not in existing:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {col} REAL")


def _migrate_finding_strategies(conn: sqlite3.Connection) -> None:
    """Populate finding_strategies from existing model_tag values, then backfill V2_1.

    - All findings with a non-empty model_tag get a row in finding_strategies.
    - Findings whose event has homeRatio <= 0.65 (from model_predictions) also
      get a U25_POISSON_V2_1 row, enabling multi-strategy membership.
    """
    now = datetime.now(timezone.utc).isoformat()

    # Populate from existing model_tag (idempotent via UNIQUE constraint)
    conn.execute("""
        INSERT OR IGNORE INTO finding_strategies (finding_id, strategy_tag, added_at)
        SELECT id, model_tag, found_at
        FROM findings
        WHERE model_tag != ''
    """)

    # Backfill U25_POISSON_V2_1 for qualifying findings (homeRatio <= 0.65)
    qualifying = conn.execute("""
        SELECT f.id
        FROM findings f
        JOIN (
            SELECT event_id,
                   lambda_home / (lambda_home + lambda_away) AS home_ratio
            FROM model_predictions
            WHERE id IN (SELECT MAX(id) FROM model_predictions GROUP BY event_id)
              AND lambda_home + lambda_away > 0
        ) mp ON mp.event_id = f.event_id
        WHERE f.model_tag IN ('OU_P_2.8_4.0_E15', 'U25_POISSON_VALUE')
          AND mp.home_ratio <= 0.65
    """).fetchall()

    for (fid,) in qualifying:
        conn.execute(
            "INSERT OR IGNORE INTO finding_strategies (finding_id, strategy_tag, added_at) VALUES (?, ?, ?)",
            (fid, "U25_POISSON_V2_1", now),
        )


def _migrate_findings_model_fields(conn: sqlite3.Connection) -> None:
    """Add model_family, market_group, ou_line to findings table."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    new_columns = [
        ("model_family", "TEXT NOT NULL DEFAULT ''"),
        ("market_group", "TEXT NOT NULL DEFAULT ''"),
        ("ou_line",      "TEXT NOT NULL DEFAULT ''"),
    ]
    for col, col_def in new_columns:
        if col not in existing:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {col} {col_def}")


def _migrate_value_bets_model_family(conn: sqlite3.Connection) -> None:
    """Add model_family and ou_line to value_bets table."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(value_bets)")}
    new_columns = [
        ("model_family", "TEXT NOT NULL DEFAULT 'OU_POISSON'"),
        ("ou_line",      "TEXT NOT NULL DEFAULT ''"),
    ]
    for col, col_def in new_columns:
        if col not in existing:
            conn.execute(f"ALTER TABLE value_bets ADD COLUMN {col} {col_def}")


def _migrate_findings_dedup(conn: sqlite3.Connection) -> None:
    """Remove duplicate findings and add unique index on (event_id, target_selection_name, target_market_name)."""
    existing_indexes = {row[1] for row in conn.execute("PRAGMA index_list(findings)")}
    if "idx_findings_unique" in existing_indexes:
        return
    # Delete all but the first row for each unique combination
    conn.execute("""
        DELETE FROM findings
        WHERE id NOT IN (
            SELECT MIN(id)
            FROM findings
            GROUP BY event_id, target_selection_name, target_market_name
        )
    """)
    conn.execute("""
        CREATE UNIQUE INDEX idx_findings_unique
        ON findings (event_id, target_selection_name, target_market_name)
    """)


def _migrate_events_tournament(conn: sqlite3.Connection) -> None:
    """Add tournament_id and tournament_name columns to events table."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(events)")}
    new_columns = [
        ("tournament_id",   "TEXT NOT NULL DEFAULT ''"),
        ("tournament_name", "TEXT NOT NULL DEFAULT ''"),
    ]
    for col, col_def in new_columns:
        if col not in existing:
            conn.execute(f"ALTER TABLE events ADD COLUMN {col} {col_def}")


def _migrate_odds_history(conn: sqlite3.Connection) -> None:
    """Add columns to odds_history introduced after the initial schema."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(odds_history)")}
    new_columns = [
        ("market_name",    "TEXT NOT NULL DEFAULT ''"),
        ("selection_name", "TEXT NOT NULL DEFAULT ''"),
        ("bookie_prob",    "REAL NOT NULL DEFAULT 0"),
    ]
    for col, col_def in new_columns:
        if col not in existing:
            conn.execute(f"ALTER TABLE odds_history ADD COLUMN {col} {col_def}")


def _migrate_fd_matches(conn: sqlite3.Connection) -> None:
    """Add columns to fd_matches introduced after the initial schema."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(fd_matches)")}
    new_columns = [
        ("provider", "TEXT NOT NULL DEFAULT 'fd'"),
    ]
    for col, col_def in new_columns:
        if col not in existing:
            conn.execute(f"ALTER TABLE fd_matches ADD COLUMN {col} {col_def}")


def _migrate_events_utc(conn: sqlite3.Connection) -> None:
    """Normalise events.start_time to UTC.

    The NT API returns start_time with a local offset (e.g. +01:00 CET).
    All other timestamps in the DB use UTC (+00:00).  Mixed offsets cause
    SQLite string comparisons in the closing-odds query to produce wrong
    results (post-kickoff odds treated as pre-kickoff).

    This migration converts every start_time that is not already UTC to UTC
    and updates the row in-place.  Safe to call repeatedly — rows already
    in UTC are left unchanged.
    """
    rows = conn.execute("SELECT event_id, start_time FROM events").fetchall()
    updated = 0
    for event_id, start_time in rows:
        if not start_time:
            continue
        try:
            dt = datetime.fromisoformat(start_time)
        except (ValueError, TypeError):
            continue
        utc_str = dt.astimezone(timezone.utc).isoformat()
        if utc_str != start_time:
            conn.execute(
                "UPDATE events SET start_time = ? WHERE event_id = ?",
                (utc_str, event_id),
            )
            updated += 1
    if updated:
        import logging
        logging.getLogger(__name__).info(
            "events UTC migration: normalised %d start_time value(s) to UTC.", updated
        )


def _migrate_purge_unknown_odds_history(conn: sqlite3.Connection) -> None:
    """Delete odds_history rows for UNKNOWN markets (player/exotic bets).

    UNKNOWN markets (goalscorer, assist, card, etc.) are never used by the
    model but account for ~84% of odds_history rows.  Going forward,
    save_event_full() skips them at ingestion.  This migration cleans up
    existing rows on first run and is idempotent thereafter.

    Also removes the corresponding orphan rows from markets and selections.
    """
    # Check if there is anything to clean up before spending time on it.
    result = conn.execute(
        "SELECT COUNT(*) FROM markets WHERE market_type_key = 'UNKNOWN'"
    ).fetchone()
    if result[0] == 0:
        return

    import logging
    log = logging.getLogger(__name__)
    log.info("Purging UNKNOWN-market rows from odds_history / markets / selections …")

    conn.execute("""
        DELETE FROM odds_history
        WHERE market_id IN (SELECT market_id FROM markets WHERE market_type_key = 'UNKNOWN')
    """)
    conn.execute("DELETE FROM selections WHERE market_id IN (SELECT market_id FROM markets WHERE market_type_key = 'UNKNOWN')")
    conn.execute("DELETE FROM markets WHERE market_type_key = 'UNKNOWN'")

    log.info("UNKNOWN-market purge complete.  Run VACUUM to reclaim disk space.")


def purge_old_odds_history(conn: sqlite3.Connection, keep_days: int = 30) -> int:
    """Delete odds_history snapshots older than *keep_days* for settled events.

    Keeps the single closing-odds row per (event_id, selection_name) so the
    backtest view remains correct.  Returns the number of rows deleted.

    Run periodically (e.g. weekly) and follow with VACUUM to reclaim disk.
    """
    result = conn.execute(f"""
        DELETE FROM odds_history
        WHERE fetched_at < datetime('now', '-{keep_days} days')
          AND id NOT IN (
              -- keep the last snapshot before kickoff for each event+selection
              SELECT oh2.id
              FROM odds_history oh2
              JOIN events e ON e.event_id = oh2.event_id
              WHERE oh2.fetched_at < e.start_time
              GROUP BY oh2.event_id, oh2.selection_name
              HAVING oh2.fetched_at = MAX(oh2.fetched_at)
          )
    """)
    deleted = result.rowcount
    if deleted:
        conn.commit()
    return deleted


def _migrate_value_bets(conn: sqlite3.Connection) -> None:
    """Add columns to value_bets that were introduced after the initial schema.

    Safe to call on both new and existing databases — columns that already
    exist are silently skipped.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(value_bets)")}
    new_columns = [
        ("market_type",    "TEXT NOT NULL DEFAULT ''"),
        ("bookie_prob",    "REAL NOT NULL DEFAULT 0"),
        ("model_version",  "TEXT NOT NULL DEFAULT ''"),
        ("classification", "TEXT NOT NULL DEFAULT ''"),
        ("bet_score",      "REAL NOT NULL DEFAULT 0"),
        ("loss_dc",        "REAL"),
        ("entropy",        "REAL"),
        ("model_tag",      "TEXT NOT NULL DEFAULT ''"),
    ]
    for col, col_def in new_columns:
        if col not in existing:
            conn.execute(f"ALTER TABLE value_bets ADD COLUMN {col} {col_def}")


def _migrate_value_bets_dedup(conn: sqlite3.Connection) -> None:
    """Remove duplicate value_bets rows and enforce a unique constraint.

    Keeps the earliest row (MIN id) for each (event_id, selection_name,
    market_type) combination. Safe to call repeatedly — skipped if the
    unique index already exists.
    """
    existing_indexes = {
        row[1]
        for row in conn.execute("PRAGMA index_list(value_bets)")
    }
    if "idx_value_bets_unique" in existing_indexes:
        return

    # Delete all but the first-detected row for each unique combination.
    conn.execute("""
        DELETE FROM value_bets
        WHERE id NOT IN (
            SELECT MIN(id)
            FROM value_bets
            GROUP BY event_id, selection_name, market_type
        )
    """)
    deleted = conn.execute("SELECT changes()").fetchone()[0]
    if deleted:
        import logging
        logging.getLogger(__name__).info(
            "value_bets dedup migration: removed %d duplicate row(s).", deleted
        )

    conn.execute("""
        CREATE UNIQUE INDEX idx_value_bets_unique
            ON value_bets(event_id, selection_name, market_type)
    """)


# ── CRUD helpers ──────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_event(conn: sqlite3.Connection, event: Event) -> None:
    try:
        start_utc = datetime.fromisoformat(event.start_time).astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError):
        start_utc = event.start_time
    conn.execute(
        """
        INSERT INTO events (event_id, event_name, start_time, fetched_at, tournament_id, tournament_name)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(event_id) DO UPDATE SET
            event_name      = excluded.event_name,
            start_time      = excluded.start_time,
            fetched_at      = excluded.fetched_at,
            tournament_id   = CASE WHEN excluded.tournament_id   != '' THEN excluded.tournament_id   ELSE tournament_id   END,
            tournament_name = CASE WHEN excluded.tournament_name != '' THEN excluded.tournament_name ELSE tournament_name END
        """,
        (event.event_id, event.event_name, start_utc, _now_iso(),
         event.tournament_id, event.tournament_name),
    )


def save_market(conn: sqlite3.Connection, market: Market) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO markets (market_id, event_id, market_name, market_type_key)
        VALUES (?, ?, ?, ?)
        """,
        (market.market_id, market.event_id, market.market_name, market.market_type_key),
    )


def save_selection(
    conn: sqlite3.Connection,
    sel: Selection,
    market_id: str,
    market_name: str,
    event_id: str,
    fetched_at: str,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO selections
            (selection_id, market_id, selection_name, selection_value, odds_raw, odds)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (sel.selection_id, market_id, sel.selection_name,
         sel.selection_value, sel._odds_raw, sel.odds),
    )
    bookie_prob = 1.0 / sel.odds if sel.odds else 0.0
    conn.execute(
        """
        INSERT INTO odds_history
            (event_id, market_id, selection_id,
             market_name, selection_name,
             odds, bookie_prob, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (event_id, market_id, sel.selection_id,
         market_name, sel.selection_name,
         sel.odds, bookie_prob, fetched_at),
    )


def save_finding(conn: sqlite3.Connection, finding: Finding) -> None:
    conn.execute(
        """
        INSERT INTO findings
            (event_id, event_name, start_time, target_market_name,
             target_selection_name, target_odds, cover_selections_json,
             o_cover, edge, found_at,
             model_family, market_group, ou_line,
             model_tag, lambda_home, lambda_away,
             lambda_negbin_h, lambda_negbin_a, k_negbin, edge_negbin)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            finding.event_id,
            finding.event_name,
            finding.start_time,
            finding.target_market_name,
            finding.target_selection_name,
            finding.target_odds,
            json.dumps(finding.cover_selections),
            finding.o_cover,
            finding.edge,
            _now_iso(),
            finding.model_family,
            finding.market_group,
            finding.ou_line,
            finding.model_tag,
            finding.lambda_home,
            finding.lambda_away,
            finding.lambda_negbin_h,
            finding.lambda_negbin_a,
            finding.k_negbin,
            finding.edge_negbin,
        ),
    )
    if finding.model_tag:
        finding_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO finding_strategies (finding_id, strategy_tag, added_at) VALUES (?, ?, ?)",
            (finding_id, finding.model_tag, _now_iso()),
        )


def save_event_full(conn: sqlite3.Connection, event: Event) -> None:
    """Save an event together with all its markets and selections.

    All odds_history rows for this batch share the same fetched_at timestamp
    so that a single sync run can be queried as a coherent snapshot.

    Markets with market_type_key == 'UNKNOWN' are skipped entirely — they are
    player/exotic markets not used by the model and would dominate odds_history.
    """
    fetched_at = _now_iso()
    save_event(conn, event)
    for market in event.markets:
        if market.market_type_key == "UNKNOWN":
            continue
        save_market(conn, market)
        for sel in market.selections:
            save_selection(conn, sel, market.market_id, market.market_name, event.event_id, fetched_at)
    conn.commit()


def save_findings_batch(
    conn: sqlite3.Connection, findings: list[Finding]
) -> None:
    for f in findings:
        save_finding(conn, f)
    conn.commit()


def enrich_findings_u25_v2(
    conn: sqlite3.Connection, findings: list[Finding]
) -> list[Finding]:
    """Enrich U25 base-filter findings with lambda metadata and apply homeRatio filter.

    For each finding that matches the U25_POISSON_V2_1 base filter
    (OU_DUTCH, Under 2.5, odds [2.8, 4.0), edge >= 15%):

    - Looks up the most recent Poisson lambda prediction for the event.
    - Logs lambda_home and lambda_away on the finding for analysis.
    - Applies the hard filter homeRatio <= 0.65:
        * If lambda is available AND homeRatio > 0.65: finding is excluded from the
          strategy (model_tag left empty; migration backfill gives it 'OU_P_2.8_4.0_E15').
        * If lambda is available AND homeRatio <= 0.65: tagged 'U25_POISSON_V2_1'.
        * If no lambda data: tagged 'U25_POISSON_V2_1' (cannot filter; include).

    max_lambda and expected_goals (EG = lambda_home + lambda_away) are NOT used as
    filters yet — they are only logged in lambda_home/lambda_away for future analysis.

    @param conn:     Open SQLite connection.
    @param findings: Raw findings from analyze_event.
    @return:         Same list with model_tag, lambda_home, lambda_away set where applicable.
    """
    import logging
    log = logging.getLogger(__name__)

    for f in findings:
        is_u25_candidate = (
            f.model_family == "OU_DUTCH"
            and "under 2.5" in f.target_selection_name.lower()
            and 2.8 <= f.target_odds < 4.0
            and f.edge >= 0.15
        )
        if not is_u25_candidate:
            continue

        row = conn.execute(
            """
            SELECT lambda_home, lambda_away
            FROM model_predictions
            WHERE event_id = ?
            ORDER BY predicted_at DESC
            LIMIT 1
            """,
            (f.event_id,),
        ).fetchone()

        if row:
            f.lambda_home, f.lambda_away = row
            eg = f.lambda_home + f.lambda_away
            home_ratio = f.lambda_home / eg if eg > 0 else 0.5
            if home_ratio > 0.65:
                log.debug(
                    "U25_V2_1 excluded (homeRatio=%.2f > 0.65): %s",
                    home_ratio, f.event_name,
                )
                # Leave model_tag = '' — migration backfill handles it
            else:
                f.model_tag = "U25_POISSON_V2_1"
        else:
            # No lambda data available — include without filter
            f.model_tag = "U25_POISSON_V2_1"

    return findings


def enrich_findings_negbin(
    conn: sqlite3.Connection, findings: list[Finding]
) -> list[Finding]:
    """Advisory: enrich OU2.5 findings with NegBin fit metadata.

    For every finding on Under 2.5 or Over 2.5 we:
      - Pull latest pre-kickoff HUB + OU2.5 + BTTS odds from odds_history.
      - De-vig each market into fair probabilities.
      - Fit NegBin (mean params + dispersion k).
      - Store muH, muA, k, and the edge of the bet selection on the finding.

    These columns are LOGGED ONLY — no filtering is applied yet. The intent is
    to build a live dataset of NegBin signals so we can validate the backtest
    (which showed combined filter edgeNb≥5% AND k≥10 lifts ROI from -12% to +11%).

    @param conn:     Open SQLite connection (events must already be saved).
    @param findings: Findings from analyze_event.
    @return:         Same list with NegBin fields populated where odds are available.
    """
    import logging
    from odds_market_analyzer.negbin import buildScoreMatrixNb
    from odds_market_analyzer.negbin_fit import fitNegbin
    from odds_market_analyzer.poisson_markets import prob_over_25, prob_under_25

    log = logging.getLogger(__name__)

    for f in findings:
        sel = (f.target_selection_name or "").strip()
        if sel not in ("Under 2.5", "Over 2.5"):
            continue

        marketProbs = _fetchMarketProbsForNegbin(conn, f.event_id, f.start_time)
        if marketProbs is None or "over25" not in marketProbs:
            continue

        try:
            nb = fitNegbin(marketProbs, step=0.10)
        except Exception as exc:
            log.debug("NegBin fit failed for %s: %s", f.event_name, exc)
            continue

        matrix = buildScoreMatrixNb(nb["muH"], nb["muA"], nb["k"])
        pBet = prob_under_25(matrix) if sel == "Under 2.5" else prob_over_25(matrix)
        f.lambda_negbin_h = nb["muH"]
        f.lambda_negbin_a = nb["muA"]
        f.k_negbin = nb["k"]
        f.edge_negbin = pBet * f.target_odds - 1.0

    return findings


K_NEGBIN_MIN = 20  # findings with k < this are rejected by the NegBin gate


def apply_negbin_k_filter(findings: list[Finding]) -> list[Finding]:
    """Reject U25_POISSON_V2_1 findings where NegBin k < K_NEGBIN_MIN.

    Backtest (N=701) showed that fat-tail fits (low k) correlate with
    significantly worse ROI for Under 2.5:
      k=10-20 -> ROI -30.93%  (N=81)
      k=20-50 -> ROI -15.64%  (N=211)
      k>=50   -> ROI  -3.68%  (N=408)

    When NegBin data is absent the finding passes unchanged -- we only
    reject when the model has data and signals fat tails.

    @param findings: List after enrich_findings_u25_v2 + enrich_findings_negbin.
    @return:         Same list; rejected findings have model_tag cleared.
    """
    import logging
    log = logging.getLogger(__name__)

    for f in findings:
        if f.model_tag != "U25_POISSON_V2_1":
            continue
        if f.k_negbin is None:
            continue  # no NegBin data -- pass through unchanged
        if f.k_negbin < K_NEGBIN_MIN:
            log.debug(
                "U25_V2_1 excluded by NegBin k=%.1f < %d: %s",
                f.k_negbin, K_NEGBIN_MIN, f.event_name,
            )
            f.model_tag = ""

    return findings


def _fetchMarketProbsForNegbin(
    conn: sqlite3.Connection, eventId: str, startTime: str
) -> dict[str, float] | None:
    """Build de-vigged market-probability dict from latest pre-kickoff odds."""
    rows = conn.execute(
        """
        SELECT market_name, selection_name, odds
        FROM odds_history
        WHERE event_id = ?
          AND fetched_at <= ?
          AND (
                market_name = 'HUB'
             OR LOWER(market_name) LIKE '%over/under 2.5%'
             OR market_name LIKE '%Begge lag scorer%'
          )
          AND id IN (
              SELECT MAX(id) FROM odds_history
              WHERE event_id = ?
                AND fetched_at <= ?
                AND (
                      market_name = 'HUB'
                   OR LOWER(market_name) LIKE '%over/under 2.5%'
                   OR market_name LIKE '%Begge lag scorer%'
                )
              GROUP BY market_name, selection_name
          )
        """,
        (eventId, startTime, eventId, startTime),
    ).fetchall()

    hub: dict[str, float] = {}
    ou: dict[str, float] = {}
    btts: dict[str, float] = {}
    for marketName, selectionName, odds in rows:
        if odds is None or odds <= 1.0:
            continue
        if marketName == "HUB":
            hub[selectionName] = odds
        elif "over/under 2.5" in marketName.lower():
            ou[selectionName] = odds
        elif "Begge lag scorer" in marketName:
            btts[selectionName] = odds

    mp: dict[str, float] = {}
    keysHub = {"Hjemme": "home", "Uavgjort": "draw", "Borte": "away"}
    if all(k in hub for k in keysHub):
        invs = {k: 1.0 / hub[k] for k in keysHub}
        s = sum(invs.values())
        for k, label in keysHub.items():
            mp[label] = invs[k] / s

    if "Under 2.5" in ou and "Over 2.5" in ou:
        iU, iO = 1.0 / ou["Under 2.5"], 1.0 / ou["Over 2.5"]
        s = iU + iO
        mp["under25"] = iU / s
        mp["over25"] = iO / s

    if "Ja" in btts and "Nei" in btts:
        iY, iN = 1.0 / btts["Ja"], 1.0 / btts["Nei"]
        s = iY + iN
        mp["btts_yes"] = iY / s
        mp["btts_no"] = iN / s

    if "over25" not in mp:
        return None
    return mp


def save_model_prediction(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    model_version: str,
    lambda_home: float,
    lambda_away: float,
    home_win_prob: float,
    draw_prob: float,
    away_win_prob: float,
    entropy: float,
    dominance_index: float,
    goal_volatility: float,
) -> None:
    """Insert one model-prediction snapshot into model_predictions.

    Rows accumulate — existing rows are never replaced — so multiple runs
    produce a time-series of model state that can be joined with odds_history
    and match results for backtesting.
    """
    conn.execute(
        """
        INSERT INTO model_predictions
            (event_id, model_version,
             lambda_home, lambda_away,
             home_win_prob, draw_prob, away_win_prob,
             entropy, dominance_index, goal_volatility,
             predicted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id, model_version,
            lambda_home, lambda_away,
            home_win_prob, draw_prob, away_win_prob,
            entropy, dominance_index, goal_volatility,
            _now_iso(),
        ),
    )
    conn.commit()


def save_nt_result(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    home_goals: int,
    away_goals: int,
    raw_status: str = "ended",
) -> None:
    """Upsert a match result fetched directly from the NT livedata API."""
    conn.execute(
        """
        INSERT INTO nt_results (event_id, home_goals, away_goals, raw_status, fetched_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(event_id) DO UPDATE SET
            home_goals = excluded.home_goals,
            away_goals = excluded.away_goals,
            raw_status = excluded.raw_status,
            fetched_at = excluded.fetched_at
        """,
        (event_id, home_goals, away_goals, raw_status, _now_iso()),
    )
    conn.commit()


def save_nt_live_id_cache(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    live_event_id: str,
) -> None:
    """Cache the NT live event ID for a DB event (upsert)."""
    conn.execute(
        """
        INSERT INTO nt_live_id_cache (event_id, live_event_id, matched_at)
        VALUES (?, ?, ?)
        ON CONFLICT(event_id) DO UPDATE SET
            live_event_id = excluded.live_event_id,
            matched_at    = excluded.matched_at
        """,
        (event_id, live_event_id, _now_iso()),
    )
    conn.commit()


def get_cached_unsettled_live_ids(conn: sqlite3.Connection) -> list[dict]:
    """Return cached live IDs for events that have no nt_results yet."""
    rows = conn.execute(
        """
        SELECT c.event_id, c.live_event_id, e.event_name, e.start_time
        FROM nt_live_id_cache c
        JOIN events e ON e.event_id = c.event_id
        LEFT JOIN nt_results nr ON nr.event_id = c.event_id
        WHERE nr.event_id IS NULL
        """,
    ).fetchall()
    return [{"event_id": r[0], "live_event_id": r[1], "event_name": r[2], "start_time": r[3]}
            for r in rows]


def save_value_bet(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    event_name: str,
    market_name: str,
    market_type: str,
    selection_name: str,
    odds: float,
    bookie_prob: float,
    model_prob: float,
    fair_odds: float,
    edge: float,
    lambda_home: float,
    lambda_away: float,
    model_version: str,
    analysis_time: str,
    classification: str = "",
    bet_score: float = 0.0,
    loss_dc: float | None = None,
    entropy: float | None = None,
    model_tag: str = "",
) -> None:
    """Insert one value-bet row into value_bets.

    Rows always accumulate so that consecutive runs build a time-series of
    detected edges, enabling ROI / CLV backtesting queries.
    """
    conn.execute(
        """
        INSERT OR IGNORE INTO value_bets
            (event_id, event_name, market_name, market_type, selection_name,
             odds, bookie_prob, model_prob, fair_odds, edge,
             lambda_home, lambda_away, model_version, analysis_time,
             classification, bet_score, loss_dc, entropy, model_tag)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id, event_name, market_name, market_type, selection_name,
            odds, bookie_prob, model_prob, fair_odds, edge,
            lambda_home, lambda_away, model_version, analysis_time,
            classification, bet_score, loss_dc, entropy, model_tag,
        ),
    )
    conn.commit()
