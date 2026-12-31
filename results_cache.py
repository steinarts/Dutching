"""
PostgreSQL cache helpers for football-data.org match data.

All functions receive an open PostgreSQL connection.
Use db.db_connection() to get one.

Usage
-----
    from db import db_connection, init_db
    from results_cache import upsert_matches, get_candidate_matches

    with db_connection() as conn:
        init_db(conn)
        n = upsert_matches(conn, "PL", raw_matches)
        candidates = get_candidate_matches(conn, "2026-03-08T15:00:00Z",
                                           window_hours=2, competition_code="PL")
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta

import psycopg

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_utc(dt_str: str) -> datetime:
    """Parse an ISO 8601 UTC string (with or without trailing Z)."""
    dt_str = dt_str.rstrip("Z").replace("+00:00", "")
    return datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)


def _row_to_dict(cursor: psycopg.Cursor, row: tuple) -> dict:
    return {col[0]: row[i] for i, col in enumerate(cursor.description)}


# ── Upsert ────────────────────────────────────────────────────────────────────

def upsert_matches(
    conn: psycopg.Connection,
    competition_code: str,
    matches: list[dict],
) -> int:
    """
    Upsert a list of raw match dicts (from football-data.org) into fd_matches.

    Returns the number of rows written.
    """
    fetched_at = _now_iso()
    count = 0

    for m in matches:
        score = m.get("score", {})
        full_time = score.get("fullTime", {})
        season = m.get("season", {})

        conn.execute(
            """
            INSERT INTO fd_matches
                (fd_match_id, competition_code, utc_date, status,
                 home_name, away_name,
                 home_goals, away_goals,
                 season_start, season_end, last_updated, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fd_match_id) DO UPDATE SET
                status       = excluded.status,
                home_goals   = excluded.home_goals,
                away_goals   = excluded.away_goals,
                last_updated = excluded.last_updated,
                fetched_at   = excluded.fetched_at
            """,
            (
                m["id"],
                competition_code,
                m.get("utcDate", ""),
                m.get("status", ""),
                m.get("homeTeam", {}).get("name", ""),
                m.get("awayTeam", {}).get("name", ""),
                full_time.get("home"),
                full_time.get("away"),
                season.get("startDate"),
                season.get("endDate"),
                m.get("lastUpdated"),
                fetched_at,
            ),
        )
        count += 1

    conn.commit()
    return count


def upsert_normalized_rows(
    conn: psycopg.Connection,
    rows: list[dict],
) -> int:
    """
    Upsert pre-normalized match dicts (from any provider) into fd_matches.

    Each dict must contain:
        fd_match_id, competition_code, utc_date, status,
        home_name, away_name, home_goals, away_goals,
        season_start, season_end, last_updated, fetched_at, provider

    Returns the number of rows written.
    """
    count = 0
    for row in rows:
        conn.execute(
            """
            INSERT INTO fd_matches
                (fd_match_id, competition_code, utc_date, status,
                 home_name, away_name,
                 home_goals, away_goals,
                 season_start, season_end, last_updated, fetched_at, provider)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fd_match_id) DO UPDATE SET
                competition_code = CASE
                    WHEN fd_matches.provider = excluded.provider
                    THEN excluded.competition_code
                    ELSE fd_matches.competition_code
                END,
                status       = excluded.status,
                home_goals   = excluded.home_goals,
                away_goals   = excluded.away_goals,
                last_updated = excluded.last_updated,
                fetched_at   = excluded.fetched_at
            """,
            (
                row["fd_match_id"],
                row["competition_code"],
                row["utc_date"],
                row["status"],
                row["home_name"],
                row["away_name"],
                row.get("home_goals"),
                row.get("away_goals"),
                row.get("season_start"),
                row.get("season_end"),
                row.get("last_updated"),
                row["fetched_at"],
                row.get("provider", "fd"),
            ),
        )
        count += 1

    conn.commit()
    return count


# ── Queries ───────────────────────────────────────────────────────────────────

def get_candidate_matches(
    conn: psycopg.Connection,
    utc_date: str,
    window_hours: int = 2,
    competition_code: str | None = None,
    provider: str | None = None,
) -> list[dict]:
    """
    Return fd_matches rows within ±window_hours of utc_date.

    utc_date may be an ISO string in any common format (with/without Z).
    Returns a list of dicts (column name → value).
    """
    pivot = _parse_utc(utc_date)
    lo = (pivot - timedelta(hours=window_hours)).strftime("%Y-%m-%dT%H:%M:%S")
    hi = (pivot + timedelta(hours=window_hours)).strftime("%Y-%m-%dT%H:%M:%S")

    filters = ["utc_date >= ?", "utc_date <= ?"]
    params = [lo, hi]
    if competition_code:
        filters.append("competition_code = ?")
        params.append(competition_code)
    if provider:
        filters.append("provider = ?")
        params.append(provider)
    sql = (
        "SELECT * FROM fd_matches WHERE "
        + " AND ".join(filters)
        + " ORDER BY utc_date"
    )

    cur = conn.execute(sql, tuple(params))
    rows = cur.fetchall()
    return [_row_to_dict(cur, r) for r in rows]


def get_match_by_id(
    conn: psycopg.Connection,
    fd_match_id: int,
) -> dict | None:
    """Return a single fd_matches row as a dict, or None if not found."""
    cur = conn.execute(
        "SELECT * FROM fd_matches WHERE fd_match_id = ?", (fd_match_id,)
    )
    row = cur.fetchone()
    return _row_to_dict(cur, row) if row else None


def get_result_for_event(
    conn: psycopg.Connection,
    nt_event_id: str,
) -> dict | None:
    """
    Return a merged dict with link metadata + fd_match data for this NT event,
    or None if no link exists.

    Keys include: fd_match_id, match_confidence, match_method, linked_at,
                  status, home_goals, away_goals, home_name, away_name, utc_date, …
    """
    cur = conn.execute(
        """
        SELECT l.nt_event_id, l.fd_match_id, l.match_confidence,
               l.match_method, l.linked_at,
               m.competition_code, m.utc_date, m.status,
               m.home_name, m.away_name, m.home_goals, m.away_goals,
               m.season_start, m.season_end, m.last_updated
        FROM nt_event_result_link l
        JOIN fd_matches m ON m.fd_match_id = l.fd_match_id
        WHERE l.nt_event_id = ?
        """,
        (nt_event_id,),
    )
    row = cur.fetchone()
    return _row_to_dict(cur, row) if row else None
