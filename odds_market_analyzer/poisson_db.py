"""
PostgreSQL persistence for Poisson fit results.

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
from datetime import datetime, timezone

from db import db_connection


DEFAULT_DB: str | None = None


def init_db(db_path: str | None = DEFAULT_DB) -> None:
    """Create the shared application schema if it does not already exist."""
    from db import init_db as init_application_db

    with db_connection(db_path) as conn:
        init_application_db(conn)


def save_fit(
    event_id: str,
    event_name: str,
    start_time: str,
    lambda_home: float,
    lambda_away: float,
    loss: float,
    *,
    db_path: str | None = DEFAULT_DB,
    fetched_at: str | None = None,
) -> None:
    """Insert a Poisson fit snapshot into poisson_fits.

    Uses an upsert keyed on (event_id, fetched_at), so re-running
    within the same second is idempotent.
    """
    if fetched_at is None:
        fetched_at = datetime.now(timezone.utc).isoformat()
    lambda_total = lambda_home + lambda_away
    with db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO poisson_fits
                (event_id, event_name, start_time,
                 lambda_home, lambda_away, lambda_total, loss, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (event_id, fetched_at) DO UPDATE SET
                event_name = EXCLUDED.event_name,
                start_time = EXCLUDED.start_time,
                lambda_home = EXCLUDED.lambda_home,
                lambda_away = EXCLUDED.lambda_away,
                lambda_total = EXCLUDED.lambda_total,
                loss = EXCLUDED.loss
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
    db_path: str | None = DEFAULT_DB,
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
        PostgreSQL connection URL, or None to use DATABASE_URL.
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

    with db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO poisson_match_fingerprint
                (event_id, fetched_at,
                 lambda_home, lambda_away, lambda_total,
                 loss_poisson, loss_dc,
                 top_scores_json, heatmap_blob, fingerprint_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (event_id) DO UPDATE SET
                fetched_at = EXCLUDED.fetched_at,
                lambda_home = EXCLUDED.lambda_home,
                lambda_away = EXCLUDED.lambda_away,
                lambda_total = EXCLUDED.lambda_total,
                loss_poisson = EXCLUDED.loss_poisson,
                loss_dc = EXCLUDED.loss_dc,
                top_scores_json = EXCLUDED.top_scores_json,
                heatmap_blob = EXCLUDED.heatmap_blob,
                fingerprint_json = EXCLUDED.fingerprint_json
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
