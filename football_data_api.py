"""
HTTP client for football-data.org v4 API.

Authentication
--------------
Set the environment variable FOOTBALL_DATA_TOKEN to your API key.
Free tier: 10 req/min, access to a limited set of competitions.

Usage
-----
    from football_data_api import get_matches

    matches = get_matches("PL", date_from="2026-03-01", date_to="2026-03-31",
                          status="FINISHED")
"""
from __future__ import annotations

import logging
import os
import time

import requests

log = logging.getLogger(__name__)

FD_BASE = "https://api.football-data.org/v4"

_MAX_RETRIES = 3
_RETRY_DELAYS = [5, 15, 60]   # seconds between retries; 60s for rate-limit


def _token() -> str:
    t = os.environ.get("FOOTBALL_DATA_TOKEN", "")
    if not t:
        raise EnvironmentError(
            "FOOTBALL_DATA_TOKEN environment variable is not set."
        )
    return t


def _session() -> requests.Session:
    sess = requests.Session()
    sess.headers.update({
        "X-Auth-Token": _token(),
        "Accept": "application/json",
    })
    return sess


def get_matches(
    competition_code: str,
    date_from: str | None = None,
    date_to: str | None = None,
    status: str | None = None,
) -> list[dict]:
    """
    Fetch matches for a competition from football-data.org v4.

    Parameters
    ----------
    competition_code : str
        e.g. "PL", "SA", "FL1", "PD", "BL1", "CL"
    date_from : str, optional
        ISO date string "YYYY-MM-DD" (inclusive)
    date_to : str, optional
        ISO date string "YYYY-MM-DD" (inclusive)
    status : str, optional
        "FINISHED", "SCHEDULED", "LIVE", etc.

    Returns
    -------
    list[dict]
        Raw match dicts from the API (the "matches" array).
    """
    url = f"{FD_BASE}/competitions/{competition_code}/matches"
    params: dict[str, str] = {}
    if date_from:
        params["dateFrom"] = date_from
    if date_to:
        params["dateTo"] = date_to
    if status:
        params["status"] = status

    sess = _session()
    last_exc: Exception | None = None

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            log.debug("GET %s params=%s (attempt %d)", url, params, attempt)
            resp = sess.get(url, params=params, timeout=30)

            if resp.status_code == 429:
                delay = _RETRY_DELAYS[min(attempt - 1, len(_RETRY_DELAYS) - 1)]
                log.warning(
                    "Rate-limited (429) on attempt %d/%d – sleeping %ds",
                    attempt, _MAX_RETRIES, delay,
                )
                time.sleep(delay)
                continue

            resp.raise_for_status()

            data = resp.json()
            matches: list[dict] = data.get("matches", [])
            log.debug(
                "Fetched %d matches for competition=%s", len(matches), competition_code
            )
            return matches

        except requests.HTTPError as exc:
            status_code = exc.response.status_code if exc.response is not None else 0
            if status_code >= 500:
                delay = _RETRY_DELAYS[min(attempt - 1, len(_RETRY_DELAYS) - 1)]
                log.warning(
                    "HTTP %s on attempt %d/%d – sleeping %ds",
                    status_code, attempt, _MAX_RETRIES, delay,
                )
                time.sleep(delay)
                last_exc = exc
            else:
                raise

        except requests.RequestException as exc:
            delay = _RETRY_DELAYS[min(attempt - 1, len(_RETRY_DELAYS) - 1)]
            log.warning(
                "Request error on attempt %d/%d: %s – sleeping %ds",
                attempt, _MAX_RETRIES, exc, delay,
            )
            time.sleep(delay)
            last_exc = exc

    raise RuntimeError(
        f"Failed to fetch matches after {_MAX_RETRIES} attempts"
    ) from last_exc
