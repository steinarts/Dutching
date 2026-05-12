"""
SQLite persistence for Poisson fit results.

Tables
------
poisson_fits
    One row per (event_id, fetched_at).  Re-running accumulates snapshots.

match_fingerprint
    One row per event_id (PRIMARY KEY).  Always overwritten with the latest
    fit so the table holds one current fingerprint per match.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB: Path = Path(__file__).parent.parent / "poisson_fits.db"

_CREATE_FITS_TABLE = """
CREATE TABLE IF NOT EXISTS poisson_fits (
    event_id     TEXT NOT NULL,
    event_name   TEXT NOT NULL,
    start_time   TEXT,
    lambda_home  REAL NOT NULL,
    lambda_away  REAL NOT NULL,
    lambda_total REAL NOT NULL,
    loss         REAL NOT NULL,
    fetched_at   TEXT NOT NULL,
    PRIMARY KEY (event_id, fetched_at)
)
"""

_CREATE_FINGERPRINT_TABLE = """
CREATE TABLE IF NOT EXISTS match_fingerprint (
    event_id         TEXT PRIMARY KEY,
    fetched_at       TEXT NOT NULL,
    lambda_home      REAL NOT NULL,
    lambda_away      REAL NOT NULL,
    lambda_total     REAL NOT NULL,
    loss_poisson     REAL NOT NULL,
    loss_dc          REAL NOT NULL,
    top_scores_json  TEXT NOT NULL,
    heatmap_blob     BLOB,
    fingerprint_json TEXT NOT NULL
)
"""


def init_db(db_path: Path = DEFAULT_DB) -> None:
    """Create both tables if they do not already exist."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(_CREATE_FITS_TABLE)
        conn.execute(_CREATE_FINGERPRINT_TABLE)
        conn.commit()


def save_fit(
    event_id: str,
    event_name: str,
    start_time: str,
    lambda_home: float,
    lambda_away: float,
    loss: float,
    *,
    db_path: Path = DEFAULT_DB,
    fetched_at: str | None = None,
) -> None:
    """Insert a Poisson fit snapshot into poisson_fits.

    Uses INSERT OR REPLACE keyed on (event_id, fetched_at), so re-running
    within the same second is idempotent.
    """
    if fetched_at is None:
        fetched_at = datetime.now(timezone.utc).isoformat()
    lambda_total = lambda_home + lambda_away
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO poisson_fits
                (event_id, event_name, start_time,
                 lambda_home, lambda_away, lambda_total, loss, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (event_id, event_name, start_time,
             lambda_home, lambda_away, lambda_total, loss, fetched_at),
        )
        conn.commit()


def build_fingerprint(
    event_id: str,
    event_name: str,
    start_time: str,
    fetched_at: str,
    result: dict,
) -> dict:
    """Build the full fingerprint dict from an analyze_event_value result."""
    return {
        "event_id": event_id,
        "event_name": event_name,
        "start_time": start_time,
        "fetched_at": fetched_at,
        "model": {
            "lambda_home": result["lambda_home"],
            "lambda_away": result["lambda_away"],
            "lambda_total": result["lambda_total"],
        },
        "loss": {
            "poisson": result["fit_loss"],
            "dc": result["dc_fit_loss"],
            "dc_rho": result["dc_rho"],
        },
        "market_probs": result["market_probs"],
        "poisson": {
            "model_probs": result["model_probs"],
            "marginal_probs": result["marginal_probs"],
            "top_scores": result["top_scores"],
        },
        "dc": {
            "model_probs": result["dc_model_probs"],
            "marginal_probs": result["dc_marginal_probs"],
            "top_scores": result["dc_top_scores"],
        },
    }


def save_fingerprint(
    event_id: str,
    event_name: str,
    start_time: str,
    result: dict,
    *,
    heatmap_blob: bytes | None = None,
    db_path: Path = DEFAULT_DB,
    fetched_at: str | None = None,
) -> None:
    """Upsert a match fingerprint (one row per event_id, always latest).

    Parameters
    ----------
    event_id, event_name, start_time
        Event identifiers from the NT API.
    result
        Full dict returned by ``analyze_event_value``.
    heatmap_blob
        Optional PNG bytes of the score-matrix heatmap.  Pass ``None``
        (default) to store NULL — the column is reserved for future use.
    db_path
        SQLite database path.
    fetched_at
        UTC ISO-8601 timestamp.  Defaults to now.
    """
    if fetched_at is None:
        fetched_at = datetime.now(timezone.utc).isoformat()

    fingerprint = build_fingerprint(
        event_id, event_name, start_time, fetched_at, result
    )
    top_scores_json = json.dumps(result["top_scores"])
    fingerprint_json = json.dumps(fingerprint)

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO match_fingerprint
                (event_id, fetched_at,
                 lambda_home, lambda_away, lambda_total,
                 loss_poisson, loss_dc,
                 top_scores_json, heatmap_blob, fingerprint_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id, fetched_at,
                result["lambda_home"],
                result["lambda_away"],
                result["lambda_total"],
                result["fit_loss"],
                result["dc_fit_loss"],
                top_scores_json,
                heatmap_blob,
                fingerprint_json,
            ),
        )
        conn.commit()
