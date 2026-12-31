"""
Match Norsk Tipping events to football-data.org / API-Sports matches.

Algorithm
---------
1. Parse event.start_time to UTC.
2. Query fd_matches within ±4 h of that UTC time (via results_cache).
3. For each candidate, compute a compound score:
   a. name_score  = average of rapidfuzz.token_set_ratio for home + away pairs,
                    after normalisation (lowercase, strip punctuation, remove
                    common suffixes, remove women markers).
   b. proximity   = 1 - |kickoff_delta_minutes| / (window_hours * 60),
                    clamped to [0, 1].  Rewards exact-time matches.
   c. comp_bonus  = 0.05 if competition_code matches (when available).
   d. total       = 0.80 * name_score + 0.15 * proximity + comp_bonus
4. Pick the best-scoring candidate:
   - name_score >= 0.9999 AND proximity >= 0.99  →  method="exact"
   - total >= 0.72                                →  method="fuzzy"
   - total <  0.72                                →  no link
5. Upsert into nt_event_result_link.
6. Unmatched events are logged at WARNING level with top-3 candidates.

Usage
-----
    from db import db_connection, init_db
    from match_results import link_nt_event_to_fd_match, get_or_link

    with db_connection() as conn:
        result = get_or_link(conn, event, competition_code="PL")
        # result is a dict with link + match data, or None
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

import psycopg

from dateutil import parser as _dateutil_parser

from models import Event
from results_cache import get_candidate_matches, get_result_for_event

log = logging.getLogger(__name__)

# ── Name normalisation ────────────────────────────────────────────────────────

_PUNCT = re.compile(r"[.\-',&()/]")
_MULTI_SPACE = re.compile(r"\s{2,}")

# Women-team markers — strip before tokenisation
_WOMEN_RE = re.compile(
    r"\b(kvinner|damer|women|ladies|femmes|frauen|mujeres?)\b"
    r"|\(kvinner\)|\(women\)|\(w\)",
    re.IGNORECASE,
)

# Lone "W" suffix/prefix used for women's teams, e.g. "Lyon W" or "W Connection"
# Only matches when surrounded by word boundaries so it doesn't eat real words.
_LONE_W_RE = re.compile(r"(?<!\w)w(?!\w)", re.IGNORECASE)

# Common club-name words that add noise; stripped from both sides before comparing
_STOPWORDS: frozenset[str] = frozenset({
    # Scandinavian / generic club suffixes
    "fc", "cf", "fk", "bk", "sc", "ac", "as", "sk", "ik", "if", "afc",
    "club", "de", "da",
    # English noise
    "city", "united", "town", "wanderers", "rovers", "athletic",
    "hotspur", "wednesday", "county", "albion", "north", "end", "palace",
})

# ── Scoring weights ───────────────────────────────────────────────────────────

_W_NAME      = 0.80   # weight for name similarity
_W_PROXIMITY = 0.15   # weight for kickoff-time proximity
_W_COMP      = 0.05   # bonus for matching competition_code

_FUZZY_THRESHOLD = 0.72   # minimum *total* score to create a link


def _normalize(name: str) -> str:
    """
    Lowercase, remove women markers, strip punctuation,
    drop stopwords, collapse whitespace.
    """
    name = name.lower()
    name = _WOMEN_RE.sub(" ", name)
    name = _LONE_W_RE.sub(" ", name)
    name = _PUNCT.sub(" ", name)
    tokens = [t for t in name.split() if t not in _STOPWORDS]
    name = " ".join(tokens)
    name = _MULTI_SPACE.sub(" ", name).strip()
    return name


def _fuzzy_name_scores(
    nt_home: str, nt_away: str,
    fd_home: str, fd_away: str,
) -> tuple[float, float]:
    """
    Return (home_score, away_score) each in [0, 1].
    Uses rapidfuzz.fuzz.token_set_ratio on normalised names.
    """
    from rapidfuzz import fuzz
    h = fuzz.token_set_ratio(_normalize(nt_home), _normalize(fd_home)) / 100.0
    a = fuzz.token_set_ratio(_normalize(nt_away), _normalize(fd_away)) / 100.0
    return h, a


def _kickoff_proximity(event_utc: datetime, cand_utc_str: str, window_hours: int) -> float:
    """
    Returns a proximity score in [0, 1].
    1.0 = same kickoff time; 0.0 = at the far edge of the window.
    """
    try:
        cand_dt = _dateutil_parser.parse(cand_utc_str)
        if cand_dt.tzinfo is None:
            cand_dt = cand_dt.replace(tzinfo=timezone.utc)
        delta_minutes = abs((cand_dt - event_utc).total_seconds()) / 60.0
        return max(0.0, 1.0 - delta_minutes / (window_hours * 60.0))
    except Exception:
        return 0.0


def _score_candidate(
    nt_home: str,
    nt_away: str,
    event_utc: datetime,
    cand: dict,
    comp_code: str | None,
    window_hours: int,
) -> dict:
    """
    Compute the compound match score for a single fd_matches candidate row.

    Returns a dict with diagnostic keys:
        home_score, away_score, name_score, proximity, comp_bonus, total
    """
    h, a = _fuzzy_name_scores(nt_home, nt_away, cand["home_name"], cand["away_name"])
    name_score = (h + a) / 2.0
    proximity  = _kickoff_proximity(event_utc, cand["utc_date"], window_hours)
    comp_bonus = _W_COMP if (
        comp_code and cand.get("competition_code") == comp_code
    ) else 0.0
    total = _W_NAME * name_score + _W_PROXIMITY * proximity + comp_bonus
    return {
        "home_score": round(h, 4),
        "away_score": round(a, 4),
        "name_score": round(name_score, 4),
        "proximity":  round(proximity, 4),
        "comp_bonus": round(comp_bonus, 4),
        "total":      round(total, 4),
    }


def _parse_start_utc(start_time: str) -> datetime:
    """Parse NT event start_time (any ISO format) to an aware UTC datetime."""
    dt = _dateutil_parser.parse(start_time)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _log_unmatched(
    event: Event,
    nt_home: str,
    nt_away: str,
    utc_str: str,
    top3: list[tuple[float, dict, dict]],
) -> None:
    """Log an unmatched event with its top-3 candidates at WARNING level."""
    lines = [
        f"No match: {event.event_name}",
        f"  NT home  : {nt_home!r}  (norm: {_normalize(nt_home)!r})",
        f"  NT away  : {nt_away!r}  (norm: {_normalize(nt_away)!r})",
        f"  Kickoff  : {utc_str}",
        "  Top candidates:",
    ]
    if not top3:
        lines.append("    (none in window)")
    for rank, (total, cand, sc) in enumerate(top3, 1):
        lines.append(
            f"    {rank}. {cand.get('home_name')} v {cand.get('away_name')}"
            f"  [{cand.get('competition_code')}  {cand.get('utc_date', '')[:16]}]"
            f"  total={total:.3f}"
            f"  (home={sc['home_score']:.2f}, away={sc['away_score']:.2f},"
            f" prox={sc['proximity']:.2f})"
        )
    log.warning("\n".join(lines))


# ── Core matching ─────────────────────────────────────────────────────────────

def link_nt_event_to_fd_match(
    conn: psycopg.Connection,
    event: Event,
    competition_code: str | None = None,
    window_hours: int = 4,
    provider: str | None = None,
) -> dict | None:
    """
    Find the best matching fd_match for this NT event and persist the link.

    Parameters
    ----------
    conn : psycopg.Connection
    event : Event
    competition_code : str, optional
        When given, applied as a hard filter on the candidate query AND
        contributes a +0.05 bonus to the compound score.
    window_hours : int
        Half-width of the kickoff time window (default: 4).
    provider : str, optional
        When given, only consider matches supplied by this provider.

    Returns
    -------
    dict with keys (nt_event_id, fd_match_id, match_confidence, match_method,
                    home_goals, away_goals, status, home_name, away_name)
    None if no suitable match was found.
    """
    try:
        event_utc = _parse_start_utc(event.start_time)
    except Exception as exc:
        log.warning("Could not parse start_time=%r for event %s: %s",
                    event.start_time, event.event_id, exc)
        return None

    utc_str = event_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    candidates = get_candidate_matches(
        conn, utc_str,
        window_hours=window_hours,
        competition_code=competition_code,
        provider=provider,
    )

    if not candidates:
        log.debug("No FD candidates for %s (%s ±%dh)",
                  event.event_name, utc_str, window_hours)
        return None

    nt_home = event.home_name
    nt_away = event.away_name

    scored: list[tuple[float, dict, dict]] = []
    for cand in candidates:
        sc = _score_candidate(
            nt_home, nt_away, event_utc, cand, competition_code, window_hours
        )
        scored.append((sc["total"], cand, sc))

    scored.sort(key=lambda x: x[0], reverse=True)
    best_total, best_cand, best_sc = scored[0]

    if best_total < _FUZZY_THRESHOLD:
        _log_unmatched(event, nt_home, nt_away, utc_str, scored[:3])
        return None

    is_exact = best_sc["name_score"] >= 0.9999 and best_sc["proximity"] >= 0.99
    method = "exact" if is_exact else "fuzzy"
    linked_at = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """
        INSERT INTO nt_event_result_link
            (nt_event_id, fd_match_id, match_confidence, match_method, linked_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(nt_event_id) DO UPDATE SET
            fd_match_id      = excluded.fd_match_id,
            match_confidence = excluded.match_confidence,
            match_method     = excluded.match_method,
            linked_at        = excluded.linked_at
        """,
        (event.event_id, best_cand["fd_match_id"],
         round(best_total, 4), method, linked_at),
    )
    conn.commit()

    log.info(
        "Linked %s -> fd_match_id=%s (%s, score=%.2f,"
        " home=%.2f, away=%.2f, prox=%.2f)",
        event.event_name, best_cand["fd_match_id"], method,
        best_total, best_sc["home_score"], best_sc["away_score"],
        best_sc["proximity"],
    )

    return {
        "nt_event_id":      event.event_id,
        "fd_match_id":      best_cand["fd_match_id"],
        "match_confidence": round(best_total, 4),
        "match_method":     method,
        "linked_at":        linked_at,
        "status":           best_cand.get("status"),
        "home_goals":       best_cand.get("home_goals"),
        "away_goals":       best_cand.get("away_goals"),
        "home_name":        best_cand.get("home_name"),
        "away_name":        best_cand.get("away_name"),
    }


def get_or_link(
    conn: psycopg.Connection,
    event: Event,
    competition_code: str | None = None,
    window_hours: int = 4,
) -> dict | None:
    """
    Return the cached link for this event (if it exists), otherwise attempt to
    create one via link_nt_event_to_fd_match.

    Returns the same dict shape as link_nt_event_to_fd_match, or None.
    """
    cached = get_result_for_event(conn, event.event_id)
    if cached is not None:
        return cached
    return link_nt_event_to_fd_match(
        conn, event,
        competition_code=competition_code,
        window_hours=window_hours,
    )
