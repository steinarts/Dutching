"""
Parse correct-score selection names into (home_goals, away_goals) tuples.

Norsk Tipping CS format (confirmed from API, 2026):
  Selection names store scores as {Winner}-{Loser}, not {Home}-{Away}:
    "Mansfield Town  2 - 1"  (selectionValue="H") → h=2, a=1
    "Arsenal  2 - 0"         (selectionValue="A") → h=0, a=2  (swap needed!)
    "Uavgjort 1 - 1"         (selectionValue="D") → h=1, a=1

  For away-wins ("A"), the first number = away goals, second = home goals.
  We must flip them to return (home_goals, away_goals).

  Catch-all: "Annet resultat" (selectionValue="" / no value) → None
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from models import Market, Selection

# Words/phrases that indicate a catch-all / "other result" selection
_CATCHALL_KEYWORDS = {
    "annet resultat",
    "alle andre",
    "other",
    "any other",
    "annet",
}

_SCORE_PATTERN = re.compile(r"(\d{1,2})\s*[-–]\s*(\d{1,2})")


def is_catchall(selection_name: str) -> bool:
    return selection_name.strip().lower() in _CATCHALL_KEYWORDS


def parse_score(
    selection_name: str, selection_value: str = ""
) -> tuple[int, int] | None:
    """
    Return (home_goals, away_goals) extracted from the selection name,
    or None if the name is a catch-all or no score pattern is found.

    selection_value must be "H", "D", or "A":
      - "H" or "D": numbers in name are already in home-away order.
      - "A": the winning team (away) score is first – flip the ordering.
    """
    if is_catchall(selection_name):
        return None
    m = _SCORE_PATTERN.search(selection_name)
    if m:
        n1, n2 = int(m.group(1)), int(m.group(2))
        if selection_value == "A":
            # Norsk Tipping lists away-win scores as {away}-{home}
            return n2, n1   # → (home_goals, away_goals)
        return n1, n2       # H or D: already home-away order
    return None


def get_scored_cs_selections(
    market: "Market",
) -> list[tuple["Selection", int, int]]:
    """
    Return [(selection, home_goals, away_goals)] for all valid CS selections:
      - Not a catch-all
      - Has a parseable score (using selectionValue to determine home/away ordering)
      - Odds > 1.0  (guards against suspended / placeholder selections)
    """
    result: list[tuple["Selection", int, int]] = []
    for sel in market.selections:
        if sel.odds <= 1.0:
            continue
        score = parse_score(sel.selection_name, sel.selection_value)
        if score is not None:
            result.append((sel, score[0], score[1]))
    return result


def get_catchall_selection(market: "Market") -> "Selection | None":
    """Return the catch-all selection if present and valid."""
    for sel in market.selections:
        if is_catchall(sel.selection_name) and sel.odds > 1.0:
            return sel
    return None
