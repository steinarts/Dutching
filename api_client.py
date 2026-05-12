"""
Norsk Tipping OddsenGameInfo API client.

Endpoints
---------
Events:  GET /OddsenGameInfo/v1/api/events/{sportId}/{from}/{to}
Markets: GET /OddsenGameInfo/v1/api/markets/{eventId}

Date format: yyyyMMdd0000 / yyyyMMdd2359  (Europe/Oslo local time)
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, date
from typing import Any

import requests
import pytz

from models import Event, Market, Selection
from market_detector import classify_all

log = logging.getLogger(__name__)

BASE_URL = "https://api.norsk-tipping.no/OddsenGameInfo/v1/api"
SPORT_ID = "FBL"
OSLO_TZ = pytz.timezone("Europe/Oslo")

# Retry settings
_MAX_RETRIES = 3
_RETRY_BACKOFF = 2.0   # seconds (doubled on each retry)


def _get_session() -> requests.Session:
    sess = requests.Session()
    sess.headers.update({"Accept": "application/json"})
    return sess


_session = _get_session()


def _fetch(url: str) -> Any:
    """Fetch JSON from the given URL with simple retry / backoff logic."""
    delay = _RETRY_BACKOFF
    last_exc: Exception | None = None

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            resp = _session.get(url, timeout=30)
            resp.raise_for_status()
            if resp.status_code == 204 or not resp.content:
                return []   # No Content – treat as empty list
            return resp.json()
        except requests.HTTPError as exc:
            # 429 or 5xx – retry
            status = exc.response.status_code if exc.response is not None else 0
            if status == 429 or status >= 500:
                log.warning(
                    "HTTP %s on attempt %d/%d – retrying in %.1fs",
                    status, attempt, _MAX_RETRIES, delay,
                )
                time.sleep(delay)
                delay *= 2
                last_exc = exc
            else:
                raise   # 4xx other than 429 – don't retry
        except requests.RequestException as exc:
            log.warning(
                "Request error on attempt %d/%d: %s – retrying in %.1fs",
                attempt, _MAX_RETRIES, exc, delay,
            )
            time.sleep(delay)
            delay *= 2
            last_exc = exc

    raise RuntimeError(
        f"Failed to fetch {url} after {_MAX_RETRIES} attempts"
    ) from last_exc


def _date_range_strings(for_date: date) -> tuple[str, str]:
    """Return (from_str, to_str) in yyyyMMddHHmm format for Europe/Oslo."""
    ds = for_date.strftime("%Y%m%d")
    return f"{ds}0000", f"{ds}2359"


def fetch_events(for_date: date) -> list[Event]:
    """Fetch all FBL events for the given date (Europe/Oslo)."""
    from_str, to_str = _date_range_strings(for_date)
    url = f"{BASE_URL}/events/{SPORT_ID}/{from_str}/{to_str}"
    log.debug("Fetching events: %s", url)
    raw = _fetch(url)

    # The response may be a list directly or wrapped in a key.
    # Norsk Tipping uses "eventList"; other keys tried as fallback.
    if isinstance(raw, list):
        event_list = raw
    elif isinstance(raw, dict):
        for key in ("eventList", "events", "data", "items", "results"):
            if key in raw:
                event_list = raw[key]
                break
        else:
            event_list = []
    else:
        event_list = []

    events = [Event.from_dict(d) for d in event_list if isinstance(d, dict)]
    log.info("Fetched %d events for %s", len(events), for_date.isoformat())
    return events


def fetch_markets(event_id: str) -> list[Market]:
    """Fetch and classify all markets for the given eventId."""
    url = f"{BASE_URL}/markets/{event_id}"
    log.debug("Fetching markets for event %s: %s", event_id, url)
    raw = _fetch(url)

    if isinstance(raw, list):
        market_list = raw
    elif isinstance(raw, dict):
        for key in ("markets", "data", "items", "results"):
            if key in raw:
                market_list = raw[key]
                break
        else:
            market_list = []
    else:
        market_list = []

    markets: list[Market] = []
    for md in market_list:
        if not isinstance(md, dict):
            continue
        m = Market.from_dict(md, event_id)
        # Parse selections
        for sd in md.get("selections", []):
            if isinstance(sd, dict):
                m.selections.append(Selection.from_dict(sd))
        markets.append(m)

    # Classify market types in-place
    classify_all(markets)

    log.debug(
        "Event %s: %d markets (%s)",
        event_id,
        len(markets),
        ", ".join(f"{m.market_type_key}:{m.market_name}" for m in markets),
    )
    return markets


def _parse_start_time(start_time_str: str) -> datetime | None:
    """
    Parse NT API startTime string to an aware datetime.

    The NT API returns ISO 8601 strings with a UTC-offset (e.g.
    "2026-03-19T12:00:00+01:00").  Falls back to localising naive values
    as Europe/Oslo.  Returns None when parsing fails.

    @param start_time_str: Raw startTime string from the NT API.
    @return: Timezone-aware datetime, or None on parse failure.
    @throws: Never – all exceptions are swallowed and logged.
    """
    if not start_time_str:
        return None
    try:
        dt = datetime.fromisoformat(start_time_str)
        if dt.tzinfo is None:
            dt = OSLO_TZ.localize(dt)
        return dt
    except (ValueError, AttributeError):
        log.debug("Could not parse start_time %r", start_time_str)
        return None


def fetch_events_with_markets(for_date: date) -> list[Event]:
    """
    Full pipeline: fetch events, filter out already-started ones, then fetch
    and attach markets for each remaining event.

    Events whose start_time is in the past are skipped entirely – their markets
    are either closed or reflect live/post-match odds which are useless for
    pre-match dutching analysis.

    @param for_date: The date (Europe/Oslo) to fetch events for.
    @return: List of not-yet-started Events with markets populated.
    @throws: RuntimeError if the underlying HTTP fetch fails after all retries.
    """
    events = fetch_events(for_date)
    now = datetime.now(pytz.utc)

    scheduled: list[Event] = []
    for event in events:
        dt = _parse_start_time(event.start_time)
        if dt is not None and dt <= now:
            log.info(
                "Skipping %s – already started at %s",
                event.event_name, event.start_time,
            )
            continue
        scheduled.append(event)

    skipped = len(events) - len(scheduled)
    if skipped:
        print(f"  Skipped {skipped} already-started event(s).")

    for i, event in enumerate(scheduled, 1):
        log.info("Fetching markets %d/%d  %s", i, len(scheduled), event.event_name)
        try:
            event.markets = fetch_markets(event.event_id)
        except Exception as exc:
            log.warning("Could not fetch markets for %s: %s", event.event_id, exc)
            event.markets = []
    return scheduled
