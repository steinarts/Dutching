"""
Identify the type of a market based on its name.

Market type keys
----------------
CS         – Correct Score / Korrekt resultat
HUB        – Pure 1X2 result market ("HUB", exactly)
OU         – Over/Under 2.5 total match goals
BTTS       – Both Teams To Score / Begge lag scorer  (pure market, not combined)
RESULT_OU  – Result + Over/Under combined ("HUB og antall mål" with 2.5 line)
UNKNOWN    – Everything else (team totals, corners, cards, combos, etc.)

Design principle: name-based detection only for OU and BTTS.
Only CS uses a fallback (bare score patterns in selection names) because
score strings like "0-0" are unambiguous.
This avoids misclassifying card/corner/team-total markets that happen to have
"Over X.5" / "Under X.5" or "Ja" / "Nei" selections.

Real market names from Norsk Tipping API (2026):
  CS:         "Korrekt resultat"
  HUB:        "HUB"                                   (pure 1X2: H, D, A)
  OU:         "Totalt antall mål - over/under 2.5"   (also 1.5, 3.5, …)
              "Totalt antall mål - Over/Under 2.5"   (capital variant)
  BTTS:       "Begge lag scorer"
  RESULT_OU:  "HUB og antall mål"                   (multiple lines: 1.5, 2.5, 3.5)
"""
from __future__ import annotations

import re as _re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from models import Market


# ── Name-based detection rules ────────────────────────────────────────────────
# Each entry: (type_key, [exact substrings that trigger this key])
# Matched case-insensitively on the (full) market name. First match wins.
#
# IMPORTANT – ordering matters:
#   CS before BTTS because "Korrekt resultat" is unambiguous.
#   BTTS must be exact enough to exclude "Begge lag scorer og over/under …" combos.
_NAME_RULES: list[tuple[str, list[str]]] = [
    ("CS", [
        "korrekt resultat",
        "correct score",
    ]),
    # RESULT_OU before BTTS so "HUB og antall mål" is caught first.
    ("RESULT_OU", [
        "hub og antall mål",
        "hub og antall mal",      # de-accented fallback
        "hub og antall m\xe5l",   # explicit unicode fallback
    ]),
    ("BTTS", [
        # Pure BTTS market – must be the exact market, not a combo or qualifier.
        # Combos like "Begge lag scorer og over/under 2.5 mål" are deliberately excluded.
        "begge lag scorer",
    ]),
    ("OU", [
        # Full game goals only – not team totals, not corners, not cards.
        # The distinguishing pattern is "totalt antall mål - over/under"
        # (with a dash separator that team-specific names don't have).
        "totalt antall mål - over/under",   # lowercase å version
        "totalt antall m\xe5l - over/under",  # unicode fallback
        "totalt antall mal - over/under",   # plain ASCII fallback
        # Capital O/U variant seen in some responses:
        "totalt antall mål - over/under",   # same, already covered
    ]),
]

# Fallback: detect CS from bare score strings in selection names
_SCORE_FULLMATCH = _re.compile(r"\d{1,2}-\d{1,2}")


def detect_market_type(market: "Market") -> str:
    """Return the market type key for this market."""
    name_lower = market.market_name.strip().lower()

    # Exclude half-time / second-half markets – they cannot be meaningfully
    # compared with the full-game Correct Score market.
    # Covers "1. omgang ...", "1. omg: ...", "2. omgang ...", etc.
    if name_lower.startswith(("1. omgang", "2. omgang", "1. omg", "2. omg",
                               "halftime", "half time", "1st half", "2nd half")):
        return "UNKNOWN"

    # Exclude combined/conditional markets that contain BTTS-like keywords.
    # Use an early exclusion so we avoid false BTTS classification.
    # Any market with "begge lag scorer" that is NOT exactly that phrase is a combo:
    _btts_exact = "begge lag scorer"
    if _btts_exact in name_lower and name_lower.strip() != _btts_exact:
        return "UNKNOWN"
    # Also exclude "HUB & begge..." and "HUB og begge..." combos
    if (
        name_lower.startswith("hub og begge")
        or name_lower.startswith("hub & begge")
        or "hub & begge" in name_lower
    ):
        return "UNKNOWN"

    # Exclude halftime/fulltime combined CS markets ("Pause/fulltid korrekt resultat")
    # and any other market names containing "/" which indicate combined markets.
    if name_lower.startswith("pause") or "pause" in name_lower:
        return "UNKNOWN"

    # Pure 1X2 market: exact name "HUB".  Must be exact to avoid matching
    # "HUB og antall mål" (which contains "hub" as a substring).
    if name_lower == "hub":
        return "HUB"

    # Name-based rules (first match wins)
    for type_key, patterns in _NAME_RULES:
        if any(p in name_lower for p in patterns):
            return type_key

    # CS fallback only: if at least two selections are bare "X-Y" scores, it's CS.
    sel_names_lower = [s.selection_name.strip().lower() for s in market.selections]
    score_count = sum(
        1 for n in sel_names_lower if _SCORE_FULLMATCH.fullmatch(n)
    )
    if score_count >= 2:
        return "CS"

    return "UNKNOWN"


def classify_all(markets: "list[Market]") -> None:
    """Assign market_type_key in-place for every market in the list."""
    for m in markets:
        m.market_type_key = detect_market_type(m)
