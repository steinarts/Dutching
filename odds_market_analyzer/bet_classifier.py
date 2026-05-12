"""
Multi-factor bet classification for the Poisson/DC value model.

Replaces the naive ``edge >= threshold`` filter with per-market quality guards
that reject noisy longshots and fits that are too uncertain.

Public API
----------
classify_bet_realistic(...)  -> classification string
bet_score(edge, model_prob)  -> float ranking score
matrix_entropy(matrix)       -> float Shannon entropy of a score matrix

Classification labels (exported as module-level constants)
----------------------------------------------------------
VALUE_STRONG  – edge >= 10%   (high confidence, clear positive EV)
VALUE_OK      – edge >=  5%   (solid positive EV, worth tracking)
WATCHLIST     – edge >=  2%   (positive EV but lower confidence)
FAIR          – edge >= -2%   (near fair value, not a value bet)
OVERPRICED    – edge < -2%    (bookie has the edge)
REJECTED      – fails a hard quality guard (never a value bet regardless of edge)
"""
from __future__ import annotations

import math


# ── Classification labels ─────────────────────────────────────────────────────

VALUE_STRONG = "VALUE_STRONG"
VALUE_OK     = "VALUE_OK"
WATCHLIST    = "WATCHLIST"
FAIR         = "FAIR"
OVERPRICED   = "OVERPRICED"
REJECTED     = "REJECTED"

# Convenience set for callers that need to check "is this actionable?"
ACTIONABLE   = frozenset({VALUE_STRONG, VALUE_OK})
NOTABLE      = frozenset({VALUE_STRONG, VALUE_OK, WATCHLIST})


# ── Entropy helper ────────────────────────────────────────────────────────────

def matrix_entropy(matrix) -> float:
    """Shannon entropy of a score probability matrix.

    Accepts both ``list[list[float]]`` (Poisson / DC) and numpy ndarrays.
    Only non-zero cells contribute (0 * log 0 ≡ 0 in information theory).
    Higher values indicate a more unpredictable match.
    """
    result = 0.0
    try:
        # numpy array path — flatten() exists on ndarrays
        flat = matrix.flatten()
        for p in flat:
            if p > 0.0:
                result -= float(p) * math.log(float(p))
    except AttributeError:
        # list-of-lists path
        for row in matrix:
            for p in row:
                if p > 0.0:
                    result -= p * math.log(p)
    return result


# ── Bet score ─────────────────────────────────────────────────────────────────

def bet_score(edge: float, model_prob: float) -> float:
    """Ranking score: edge × model_prob.

    Combines edge magnitude with selection probability so high-edge
    longshots are down-weighted relative to highly probable selections.
    A bet with a 10% edge at 30% probability scores the same as one
    with a 15% edge at 20% probability.
    """
    return edge * model_prob


# ── Market-type normalisation ─────────────────────────────────────────────────

_STANDARD_TYPES = {"BTTS", "OU", "HUB", "1X2"}


def _normalise_type(market_type: str) -> str:
    """Return an upper-cased canonical market type tag."""
    return market_type.strip().upper()


# ── Core classifier ───────────────────────────────────────────────────────────

def classify_bet_realistic(
    *,
    market_type: str,
    edge: float,
    model_prob: float,
    odds: float,
    loss_dc: float | None,
    entropy: float | None,
) -> str:
    """Classify a potential value bet using multi-factor quality guards.

    Parameters
    ----------
    market_type : one of "CS", "COMBO", "BTTS", "OU", "HUB" / "1X2"
    edge        : ``bookmaker_odds * model_prob - 1``
    model_prob  : Poisson / DC model probability in (0, 1]
    odds        : raw bookmaker odds
    loss_dc     : DC fit loss (lower is better); None if unavailable
    entropy     : Shannon entropy of the DC score matrix; None if unavailable

    Returns
    -------
    One of: VALUE_STRONG, VALUE_OK, WATCHLIST, FAIR, OVERPRICED, REJECTED
    """
    mt = _normalise_type(market_type)

    # ── 1. Global hard rejections ──────────────────────────────────────────────
    if model_prob <= 0.0:
        return REJECTED
    if odds <= 1.01:
        return REJECTED
    # Poor DC fit → the lambda estimates are unreliable; reject everything.
    if loss_dc is not None and loss_dc > 0.005:
        return REJECTED

    # ── 2. Market-specific guards ─────────────────────────────────────────────
    if mt == "CS":
        if model_prob < 0.05:
            return REJECTED
        if odds > 30.0:
            return REJECTED
        if entropy is not None and entropy > 2.8:
            return REJECTED
        # CS requires a stronger edge than standard markets to be actionable.
        if edge >= 0.12:
            return VALUE_STRONG
        if edge >= 0.07:
            return VALUE_OK
        if edge >= 0.04:
            return WATCHLIST
        if edge >= -0.02:
            return FAIR
        return OVERPRICED

    if mt == "COMBO":
        if model_prob < 0.12:
            return REJECTED
        if odds > 6.0:
            return REJECTED
        # Fall through to standard edge thresholds below.

    elif mt in _STANDARD_TYPES:
        # BTTS / OU / HUB (1X2) — reject implausible model probabilities.
        if model_prob < 0.18:
            return REJECTED

    # ── 3. Edge-based classification (standard + combo) ───────────────────────
    if edge >= 0.10:
        return VALUE_STRONG
    if edge >= 0.05:
        return VALUE_OK
    if edge >= 0.02:
        return WATCHLIST
    if edge >= -0.02:
        return FAIR
    return OVERPRICED


# ── Market-specific heuristic labels ─────────────────────────────────────────
# Lightweight domain-knowledge classifiers that augment (not replace) the
# generic classify_bet_realistic result.  They encode specific structural
# conditions—e.g. a low away lambda being the primary driver of BTTS No
# value—that the generic classifier cannot express.

BTTS_NO_STRONG    = "BTTS_NO_STRONG"
BTTS_NO_OK        = "BTTS_NO_OK"
BTTS_NO_WATCHLIST = "BTTS_NO_WATCHLIST"
BTTS_NO_PASS      = "BTTS_NO_PASS"

UNDER35_STRONG    = "UNDER35_STRONG"
UNDER35_OK        = "UNDER35_OK"
UNDER35_WATCHLIST = "UNDER35_WATCHLIST"
UNDER35_PASS      = "UNDER35_PASS"


def classify_btts_no_candidate(
    lambda_home: float,
    lambda_away: float,
    edge: float,
    odds: float,
) -> str:
    """Heuristic label for a BTTS-No selection based on fitted lambdas.

    The BTTS No case is most reliable when the away team has a low expected
    goal rate (the primary risk to a clean-sheet scenario is the away attack).
    A high home lambda is a secondary supporting factor.

    Returns one of: BTTS_NO_STRONG, BTTS_NO_OK, BTTS_NO_WATCHLIST, BTTS_NO_PASS.
    """
    if lambda_away <= 0.75 and edge >= 0.10 and odds <= 2.50:
        return BTTS_NO_STRONG
    if lambda_away <= 0.95 and edge >= 0.07 and odds <= 2.70:
        return BTTS_NO_OK
    if lambda_away <= 1.05 and edge >= 0.03:
        return BTTS_NO_WATCHLIST
    return BTTS_NO_PASS


def classify_under35_candidate(
    lambda_home: float,
    lambda_away: float,
    edge: float,
    odds: float,
) -> str:
    """Heuristic label for an Under-3.5-goals selection based on fitted lambdas.

    The Under 3.5 case is most reliable when the combined expected goal rate is
    clearly below the threshold.  A low away lambda is a secondary strengthening
    factor (fewer away goals → less variance from the away team).

    Returns one of: UNDER35_STRONG, UNDER35_OK, UNDER35_WATCHLIST, UNDER35_PASS.
    """
    lambda_total = lambda_home + lambda_away
    if lambda_total <= 2.60 and edge >= 0.10 and odds <= 2.00:
        return UNDER35_STRONG
    if lambda_total <= 2.90 and edge >= 0.06:
        return UNDER35_OK
    if lambda_total <= 3.10 and edge >= 0.03:
        return UNDER35_WATCHLIST
    return UNDER35_PASS
