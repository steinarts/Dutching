"""
Pure dutching math – no project dependencies.

O_cover  = 1 / sum(1 / O_i)
  Synthetic odds for the same event outcome, constructed by dutching
  the correct-score market selections. Both target and cover lose if
  the outcome goes the other way — this is NOT a hedge or arbitrage.

edge = O_target / O_cover - 1
  Internal market mispricing: positive when the correct-score market
  implies a more generous price than the direct over/under market.
"""


def o_cover(odds_list: list[float]) -> float:
    """
    Compute the synthetic odds from a list of correct-score selection odds.
    Skips any odds <= 1.0 (suspended / invalid).
    Raises ValueError if no valid odds remain.
    """
    valid = [o for o in odds_list if o > 1.0]
    if not valid:
        raise ValueError("No valid odds (>1.0) in cover list")
    implied_total = sum(1.0 / o for o in valid)
    return 1.0 / implied_total


def edge(target_odds: float, cover_implied_odds: float) -> float:
    """edge = O_target / O_cover - 1"""
    return target_odds / cover_implied_odds - 1.0


def compute_dutching(
    target_odds: float, cover_odds_list: list[float]
) -> tuple[float, float]:
    """
    Returns (O_cover, edge) rounded to 4 decimal places.
    Raises ValueError if odds are invalid.
    """
    oc = o_cover(cover_odds_list)
    e = edge(target_odds, oc)
    return round(oc, 4), round(e, 4)
