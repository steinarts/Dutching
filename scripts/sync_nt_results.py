"""
CLI: Fetch match results directly from the Norsk Tipping livedata API.

NT uses two different event ID systems:
  - Pre-match odds API  (805xxxx.1) → stored in our events table
  - Live events API     (804xxxx.1) → required by the livedata endpoint

Strategy:
  1. Fetch /api/liveevents/FBL  → list of {live_event_id, homeParticipant,
     awayParticipant, startTime} for all currently live / recently ended events.
  2. Fuzzy-match each live event to unsettled events in value_bets by team
     name overlap + kickoff time proximity.
  3. Fetch /api/livedata/{live_event_id} for matched events.
  4. When eventStatus == "ended", save score to nt_results using the DB event_id.

Usage
-----
    python scripts/sync_nt_results.py
    python scripts/sync_nt_results.py --verbose
    python scripts/sync_nt_results.py --lookback-hours 8
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import requests

from db import db_connection, init_db, save_nt_result, save_nt_live_id_cache, get_cached_unsettled_live_ids

_BASE_URL      = "https://api.norsk-tipping.no/OddsenGameInfo/v1/api"
_LIVEEVENTS_URL = f"{_BASE_URL}/liveevents/FBL"
_LIVEDATA_URL   = f"{_BASE_URL}/livedata/{{event_id}}"
_REQUEST_DELAY  = 0.3   # seconds between NT API calls

# Minimum overlap score (0–1) to accept a home+away name match
_MATCH_THRESHOLD   = 0.35
# Maximum kickoff time difference (hours) to consider two events the same match
_TIME_TOLERANCE_H  = 3.0
# Minutes after kickoff before we treat a non-ended match as finished
_MATCH_DONE_MINUTES = 150  # 90 min play + ~60 min buffer for ET/delays


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync NT livedata match results into nt_results table"
    )
    parser.add_argument("--db", metavar="URL", help="PostgreSQL connection URL (default: DATABASE_URL)")
    parser.add_argument("--lookback-hours", type=int, default=6, metavar="N",
                        help="Consider events whose start_time is within the last N hours (default: 6)")
    parser.add_argument("--verbose", action="store_true")
    return parser.parse_args()


# ── helpers ───────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# Characters that don't decompose via NFD — map them manually
_CHAR_MAP = str.maketrans({
    'å': 'a', 'ø': 'o', 'æ': 'ae',
    'ö': 'o', 'ü': 'u', 'ä': 'a',
    'ñ': 'n', 'ß': 'ss', 'ł': 'l',
    'ș': 's', 'ț': 't', 'ğ': 'g', 'ı': 'i', 'ş': 's',
})


def _norm_words(name: str) -> list[str]:
    """Lowercase, transliterate, strip punctuation, return significant words."""
    name = name.lower().translate(_CHAR_MAP)
    # Strip remaining diacritics (é→e, ó→o, ć→c …) via NFD decomposition
    name = unicodedata.normalize('NFD', name)
    name = ''.join(c for c in name if unicodedata.category(c) != 'Mn')
    words = re.sub(r"[^a-z0-9 ]", " ", name).split()
    stopwords = {"fc", "sc", "bk", "sp", "if", "fk", "sk", "ac", "as", "cd",
                 "cf", "rj", "mg", "ba", "pr", "rs", "il", "bf", "hb", "sb",
                 "the", "de", "do", "da", "di", "af", "of", "and", "og"}
    return [w for w in words if len(w) >= 2 and w not in stopwords]


def _overlap(a: list[str], b: list[str]) -> float:
    """Word-overlap ratio between two normalised name word lists (0–1)."""
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    return len(sa & sb) / max(len(sa), len(sb))


def _time_diff_h(iso1: str, iso2: str) -> float:
    """Absolute difference in hours between two ISO timestamps."""
    try:
        dt1 = datetime.fromisoformat(iso1).astimezone(timezone.utc)
        dt2 = datetime.fromisoformat(iso2).astimezone(timezone.utc)
        return abs((dt1 - dt2).total_seconds()) / 3600.0
    except (ValueError, TypeError):
        return 999.0


# Statuses NT explicitly marks as finished
_FINAL_STATUSES = {"ended", "after_ot", "after_penalties"}


def _is_result_final(status: str, start_time_iso: str) -> bool:
    """Return True if the livedata result can be treated as the final score."""
    if status in _FINAL_STATUSES:
        return True
    # Fallback: if enough time has elapsed since kickoff, freeze the score
    try:
        kickoff = datetime.fromisoformat(start_time_iso).astimezone(timezone.utc)
        elapsed_min = (datetime.now(timezone.utc) - kickoff).total_seconds() / 60
        return elapsed_min >= _MATCH_DONE_MINUTES
    except (ValueError, TypeError):
        return False


# ── NT API calls ──────────────────────────────────────────────────────────────

def _fetch_live_events() -> list[dict]:
    """GET /api/liveevents/FBL → list of live/recent NT football events."""
    try:
        resp = requests.get(_LIVEEVENTS_URL, timeout=10)
        if resp.status_code == 200:
            return resp.json().get("eventList", [])
        logging.getLogger(__name__).warning(
            "liveevents returned HTTP %d", resp.status_code
        )
    except requests.RequestException as exc:
        logging.getLogger(__name__).warning("liveevents request failed: %s", exc)
    return []


def _fetch_livedata(live_event_id: str) -> dict | None:
    """GET /api/livedata/{id} → score dict or None on 204/error."""
    url = _LIVEDATA_URL.format(event_id=live_event_id)
    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            return resp.json()
    except requests.RequestException as exc:
        logging.getLogger(__name__).warning(
            "livedata request failed for %s: %s", live_event_id, exc
        )
    return None


# ── DB query ──────────────────────────────────────────────────────────────────

def _unsettled_events(conn, cutoff_utc: str) -> list[dict]:
    """Return unsettled events (from findings OR value_bets) within the lookback window."""
    rows = conn.execute(
        """
        SELECT DISTINCT e.event_id, e.event_name, e.start_time
        FROM events e
        LEFT JOIN nt_results nr ON nr.event_id = e.event_id
        WHERE e.start_time < ?
          AND e.start_time > ?
          AND nr.event_id IS NULL
          AND (
              EXISTS (SELECT 1 FROM findings f WHERE f.event_id = e.event_id)
              OR EXISTS (SELECT 1 FROM value_bets vb WHERE vb.event_id = e.event_id)
          )
        ORDER BY e.start_time
        """,
        (_now_iso(), cutoff_utc),
    ).fetchall()
    return [{"event_id": r[0], "event_name": r[1], "start_time": r[2]}
            for r in rows]


# ── matching ──────────────────────────────────────────────────────────────────

def _match_live_to_db(
    live_events: list[dict],
    db_events: list[dict],
    log: logging.Logger,
) -> list[tuple[dict, dict]]:
    """
    Pair each live event to the best-matching DB event.

    Returns list of (live_event, db_event) pairs that pass the threshold.
    Each DB event is matched at most once.
    """
    used_db: set[str] = set()
    pairs: list[tuple[dict, dict]] = []

    for le in live_events:
        live_home_words = _norm_words(le.get("homeParticipant", ""))
        live_away_words = _norm_words(le.get("awayParticipant", ""))
        live_start      = le.get("startTime", "")
        live_id         = le.get("eventId", "")

        best_score  = 0.0
        best_db     = None

        for db_ev in db_events:
            if db_ev["event_id"] in used_db:
                continue

            # Split "Home - Away" from event_name
            parts = db_ev["event_name"].split(" - ", 1)
            if len(parts) != 2:
                continue
            db_home_words = _norm_words(parts[0])
            db_away_words = _norm_words(parts[1])

            home_score = _overlap(live_home_words, db_home_words)
            away_score = _overlap(live_away_words, db_away_words)
            combined   = (home_score + away_score) / 2.0

            tdiff = _time_diff_h(live_start, db_ev["start_time"])
            if tdiff > _TIME_TOLERANCE_H:
                continue

            if combined > best_score:
                best_score = combined
                best_db    = db_ev

        if best_db and best_score >= _MATCH_THRESHOLD:
            used_db.add(best_db["event_id"])
            pairs.append((le, best_db))
            log.debug(
                "MATCH  live=%s  db=%s  score=%.2f  '%s' ↔ '%s'",
                live_id, best_db["event_id"], best_score,
                le.get("eventName", ""), best_db["event_name"],
            )
        elif best_db:
            log.debug(
                "NO MATCH  live=%s  best_score=%.2f (< %.2f)  '%s'",
                live_id, best_score, _MATCH_THRESHOLD, le.get("eventName", ""),
            )

    return pairs


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    log = logging.getLogger(__name__)

    cutoff = (
        datetime.now(timezone.utc) - timedelta(hours=args.lookback_hours)
    ).isoformat()

    settled = skipped = no_data = no_match = 0

    with db_connection(args.db) as conn:
        init_db(conn)

        db_events = _unsettled_events(conn, cutoff)
        log.info("Unsettled events to check: %d (lookback %dh)",
                 len(db_events), args.lookback_hours)

        if not db_events:
            print("\nDone. settled=0  (no unsettled events in window)")
            return

        live_events = _fetch_live_events()
        log.info("Live events from NT API: %d", len(live_events))

        if not live_events:
            print("\nDone. settled=0  (NT liveevents returned nothing)")
            return

        pairs = _match_live_to_db(live_events, db_events, log)
        log.info("Matched %d live events to DB events", len(pairs))

        # Save matched live_ids to cache immediately (even if not ended yet)
        for live_ev, db_ev in pairs:
            save_nt_live_id_cache(
                conn,
                event_id=db_ev["event_id"],
                live_event_id=live_ev["eventId"],
            )

        # Poll all cached unsettled events — includes events matched in
        # previous runs whose live_id has since left the liveevents listing.
        cached = get_cached_unsettled_live_ids(conn)
        log.info("Cached unsettled live IDs to poll: %d", len(cached))

        polled: set[str] = set()
        for ev in cached:
            live_id = ev["live_event_id"]
            if live_id in polled:
                continue
            polled.add(live_id)

            data = _fetch_livedata(live_id)
            time.sleep(_REQUEST_DELAY)

            if data is None:
                log.debug("%s  →  no livedata (204)", live_id)
                no_data += 1
                continue

            status = data.get("eventStatus", "")
            score  = data.get("currentScore", {})
            home   = score.get("home")
            away   = score.get("away")

            if not _is_result_final(status, ev["start_time"]):
                log.debug("%s  →  %s (not done yet)", live_id, status)
                skipped += 1
                continue

            if home is None or away is None:
                log.warning("%s  →  final but score missing: %s", live_id, data)
                skipped += 1
                continue

            save_nt_result(
                conn,
                event_id=ev["event_id"],
                home_goals=int(home),
                away_goals=int(away),
                raw_status=status,
            )
            log.info(
                "SAVED  %s  %d-%d  (live_id=%s)",
                ev["event_name"], home, away, live_id,
            )
            settled += 1

        # Unmatched DB events (not in cache at all)
        cached_db_ids = {ev["event_id"] for ev in cached}
        no_match = sum(1 for e in db_events if e["event_id"] not in cached_db_ids)

    print(
        f"\nDone. settled={settled}  skipped={skipped}"
        f"  no_data={no_data}  no_match={no_match}"
        f"  (from {len(db_events)} unsettled, {len(live_events)} live)"
    )


if __name__ == "__main__":
    main()
