"""
Dutching rule definitions and analysis engine.

Each DutchRule maps one selection in a non-CS market to a subset of
correct-score outcomes, defined by a predicate on (home_goals, away_goals).

Real API selection names observed (Norsk Tipping, 2026):
  OU market:       "Over 2.5", "Under 2.5"
  BTTS market:     "Ja", "Nei"
  RESULT_OU:       "{Team} og Over 2.5 mål", "{Team} og Under 2.5 mål",
                   "{Team} And Over 2.5 Goals"  (English variants exist!)
                   selectionValue = "H" / "D" / "A"
  CS market:       "0-0", "1-0", "2-1", … , "Annet resultat"

Rule numbering follows the spec:
  Rule1     Under 2.5      ↔ CS total goals ≤ 2
  Rule1.1   Over 2.5       ↔ CS total goals > 2
  Rule2     Home & U2.5    ↔ CS home-win and total goals ≤ 2
  Rule2.1   Home & O2.5    ↔ CS home-win and total goals > 2
  Rule3     Draw & U2.5    ↔ CS draw and total goals ≤ 2
  Rule4     Away & U2.5    ↔ CS away-win and total goals ≤ 2
  Rule4.1   Away & O2.5    ↔ CS away-win and total goals > 2
  Rule5     BTTS Yes       ↔ CS both teams scored
  Rule5.1   BTTS No        ↔ CS at least one team scored 0
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, TYPE_CHECKING

from dutch_math import compute_dutching
from score_parser import get_scored_cs_selections, get_catchall_selection

if TYPE_CHECKING:
    from models import Event, Market, Selection, Finding


@dataclass
class DutchRule:
    rule_id: str
    # The market type key this rule applies to ("OU", "BTTS", "RESULT_OU")
    target_market_type: str
    # Substrings to look for in selection_name (case-insensitive). Any match triggers.
    selection_name_keywords: list[str]
    # Optional filter on selectionValue ("H", "D", "A", or "" = don't care)
    selection_value: str
    # Predicate over CS scores: (home_goals, away_goals) -> bool
    cs_filter: Callable[[int, int], bool]
    # If True, also include the "Annet resultat" catch-all when available
    include_catchall: bool = False
    # Model family tag — used for routing and reporting
    # "OU_DUTCH" | "RESULT_OU_DUTCH" | "BTTS_DUTCH"
    model_family: str = ""


RULES: list[DutchRule] = [
    # ── Over/Under 2.5 (OU market) ─────────────────────────────────────────
    # Kept for analysis. Not a primary betting signal — see upcoming filter.
    DutchRule(
        rule_id="Rule1",
        target_market_type="OU",
        selection_name_keywords=["under 2.5", "under 2,5"],
        selection_value="",
        cs_filter=lambda h, a: h + a <= 2,
        model_family="OU_DUTCH",
    ),
    DutchRule(
        rule_id="Rule1.1",
        target_market_type="OU",
        selection_name_keywords=["over 2.5", "over 2,5"],
        selection_value="",
        cs_filter=lambda h, a: h + a > 2,
        model_family="OU_DUTCH",
    ),
    # ── Result + Over/Under 2.5 combined (RESULT_OU market) ────────────────
    # Pending validation of base OU2.5 — not promoted as betting signals.
    # Matching uses selectionValue ("H"/"D"/"A") + "over 2.5"/"under 2.5" in name.
    DutchRule(
        rule_id="Rule2",
        target_market_type="RESULT_OU",
        selection_name_keywords=["under 2.5", "under 2,5"],
        selection_value="H",
        cs_filter=lambda h, a: h > a and h + a <= 2,
        model_family="RESULT_OU_DUTCH",
    ),
    DutchRule(
        rule_id="Rule2.1",
        target_market_type="RESULT_OU",
        selection_name_keywords=["over 2.5", "over 2,5"],
        selection_value="H",
        cs_filter=lambda h, a: h > a and h + a > 2,
        model_family="RESULT_OU_DUTCH",
    ),
    DutchRule(
        rule_id="Rule3",
        target_market_type="RESULT_OU",
        selection_name_keywords=["under 2.5", "under 2,5"],
        selection_value="D",
        cs_filter=lambda h, a: h == a and h + a <= 2,
        model_family="RESULT_OU_DUTCH",
    ),
    # Rule3.1 omitted (not in spec)
    DutchRule(
        rule_id="Rule4",
        target_market_type="RESULT_OU",
        selection_name_keywords=["under 2.5", "under 2,5"],
        selection_value="A",
        cs_filter=lambda h, a: a > h and h + a <= 2,
        model_family="RESULT_OU_DUTCH",
    ),
    DutchRule(
        rule_id="Rule4.1",
        target_market_type="RESULT_OU",
        selection_name_keywords=["over 2.5", "over 2,5"],
        selection_value="A",
        cs_filter=lambda h, a: a > h and h + a > 2,
        model_family="RESULT_OU_DUTCH",
    ),
    # ── BTTS ────────────────────────────────────────────────────────────────
    DutchRule(
        rule_id="Rule5",
        target_market_type="BTTS",
        selection_name_keywords=["ja", "btts yes", "yes"],
        selection_value="",
        cs_filter=lambda h, a: h > 0 and a > 0,
        model_family="BTTS_DUTCH",
    ),
    DutchRule(
        rule_id="Rule5.1",
        target_market_type="BTTS",
        selection_name_keywords=["nei", "btts no", "no"],
        selection_value="",
        cs_filter=lambda h, a: h == 0 or a == 0,
        model_family="BTTS_DUTCH",
    ),
]


def find_rule(sel: "Selection", market_type: str) -> DutchRule | None:
    """
    Return the first matching rule for this selection, or None.
    Matches on: market_type, selection_name_keywords, and selectionValue (if specified).
    """
    name_lower = sel.selection_name.strip().lower()
    for rule in RULES:
        if rule.target_market_type != market_type:
            continue
        # Check selection_value filter (if the rule specifies one)
        if rule.selection_value and sel.selection_value != rule.selection_value:
            continue
        # Check keyword match
        if any(kw in name_lower for kw in rule.selection_name_keywords):
            return rule
    return None


# ── Analysis engine ──────────────────────────────────────────────────────────

def analyze_event(
    event: "Event",
    min_edge: float = 0.02,
    max_edge: float = 0.30,
) -> "list[Finding]":
    """
    Find all dutching opportunities in the event; return a list of Findings.

    For each non-CS market selection:
      1. Match against a DutchRule (by market type + selection name + selectionValue)
      2. Filter CS selections by the rule's predicate
      3. Compute O_cover and edge
      4. Keep if min_edge <= edge <= max_edge

    @param event:     The event to analyse.
    @param min_edge:  Minimum edge to report (default 2%).
    @param max_edge:  Maximum edge to report (default 30%). Findings above this
                      threshold typically indicate thin markets with inconsistent
                      pricing rather than genuine dutching opportunities.
    @return: List of Finding objects within the edge bounds.
    """
    from models import Finding  # local import avoids circular at module level

    findings: list[Finding] = []

    cs_market = _find_cs_market(event)
    if cs_market is None:
        return findings

    scored_cs = get_scored_cs_selections(cs_market)
    catchall_sel = get_catchall_selection(cs_market)

    for market in event.markets:
        if market.market_type_key in ("CS", "UNKNOWN"):
            continue

        for sel in market.selections:
            if sel.odds <= 2.0:
                continue

            rule = find_rule(sel, market.market_type_key)
            if rule is None:
                continue

            # Filter CS by the rule's predicate
            matched = [(s, h, a) for (s, h, a) in scored_cs if rule.cs_filter(h, a)]

            if len(matched) > 6:
                continue

            if not matched and not (rule.include_catchall and catchall_sel is not None):
                continue
            if not matched:
                # No explicit CS scores match; only the catch-all covers this.
                # Skip: meaningful math requires at least one explicit score.
                continue

            cover_odds = [s.odds for (s, _, _) in matched]
            cover_names_odds: list[tuple[str, float]] = [
                (s.selection_name, s.odds) for (s, _, _) in matched
            ]

            # Add catch-all to cover where the rule asks for it
            if rule.include_catchall and catchall_sel is not None:
                cover_odds.append(catchall_sel.odds)
                cover_names_odds.append(
                    (catchall_sel.selection_name, catchall_sel.odds)
                )

            try:
                oc, e = compute_dutching(sel.odds, cover_odds)
            except ValueError:
                continue

            if e < min_edge or e > max_edge:
                continue

            # Derive ou_line from the selection name (e.g. "Under 2.5" → "2.5")
            ou_line = ""
            if market.market_type_key in ("OU", "RESULT_OU"):
                m = re.search(r'(\d+[,.]\d+)', sel.selection_name)
                if m:
                    ou_line = m.group(1).replace(",", ".")

            findings.append(
                Finding(
                    event_name=event.event_name,
                    start_time=event.start_time,
                    event_id=event.event_id,
                    target_market_name=market.market_name,
                    target_selection_name=sel.selection_name,
                    target_odds=sel.odds,
                    cover_selections=cover_names_odds,
                    o_cover=oc,
                    edge=e,
                    model_family=rule.model_family,
                    market_group=market.market_type_key,
                    ou_line=ou_line,
                )
            )

    return findings


def _find_cs_market(event: "Event") -> "Market | None":
    return next((m for m in event.markets if m.market_type_key == "CS"), None)
