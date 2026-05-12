"""
Dixon-Coles low-score correction for the Poisson goal model.

The original Poisson model under-estimates 0-0 and 1-1 draws and
over-estimates 1-0 and 0-1 results compared to observed frequencies.
Dixon & Coles (1997) introduce a correction factor tau that adjusts the
four low-scoring cells of the score matrix.

Reference
---------
Dixon, M. J. & Coles, S. G. (1997). Modelling association football scores
and inefficiencies in the football betting market.
Applied Statistics, 46(2), 265-280.

Usage
-----
    from odds_market_analyzer.dixon_coles import build_dc_score_matrix, DC_DEFAULT_RHO

    poisson_matrix = build_score_matrix(lh, la)
    dc_matrix = build_dc_score_matrix(poisson_matrix, lh, la, rho=DC_DEFAULT_RHO)

Notes
-----
- This module only applies a *fixed* rho.  Historical estimation of rho
  from match data is not implemented here.
- rho < 0 is the typical empirical finding, boosting 0-0 and 1-1 while
  dampening 1-0 and 0-1 relative to raw Poisson.
- The DC matrix is renormalised after applying tau so that probabilities
  still sum to 1.
"""
from __future__ import annotations

from odds_market_analyzer.poisson_markets import Matrix

# Typical empirical value from the DC paper (negative).
# Negative rho boosts 0-0 / 1-1. Positive rho would do the opposite.
DC_DEFAULT_RHO: float = -0.10


def tau(i: int, j: int, lh: float, la: float, rho: float) -> float:
    """Dixon-Coles correction factor for the (i, j) scoreline cell.

    Only the four low-score cells (i+j <= 1) receive a non-unity factor.
    All other cells return 1.0 (no adjustment).

    Parameters
    ----------
    i, j : int
        Home goals, away goals.
    lh, la : float
        Fitted Poisson goal-rate parameters.
    rho : float
        Correlation parameter.  Typically in the range (-0.2, 0).
    """
    if i == 0 and j == 0:
        return 1.0 - lh * la * rho
    if i == 0 and j == 1:
        return 1.0 + lh * rho
    if i == 1 and j == 0:
        return 1.0 + la * rho
    if i == 1 and j == 1:
        return 1.0 - rho
    return 1.0


def build_dc_score_matrix(
    poisson_matrix: Matrix,
    lh: float,
    la: float,
    rho: float = DC_DEFAULT_RHO,
) -> Matrix:
    """Apply the Dixon-Coles tau correction and renormalise.

    Parameters
    ----------
    poisson_matrix : Matrix
        Score matrix as returned by ``build_score_matrix(lh, la)``.
    lh, la : float
        Fitted home / away goal-rate parameters (used by tau).
    rho : float
        DC correlation parameter.  Default: ``DC_DEFAULT_RHO``.

    Returns
    -------
    Matrix
        DC-adjusted score matrix with the same dimensions, renormalised
        so that all cell probabilities sum to 1.
    """
    n = len(poisson_matrix)
    dc: Matrix = [
        [
            poisson_matrix[i][j] * tau(i, j, lh, la, rho)
            for j in range(len(poisson_matrix[i]))
        ]
        for i in range(n)
    ]
    total = sum(dc[i][j] for i in range(n) for j in range(len(dc[i])))
    if total <= 0.0:
        # Defensive fallback — should not happen with valid lambdas and
        # a rho value that keeps all tau factors positive.
        return poisson_matrix
    return [[dc[i][j] / total for j in range(len(dc[i]))] for i in range(n)]


def compute_dc_loss(
    dc_model_probs: dict[str, float],
    market_probs: dict[str, float],
    weights: dict[str, float],
) -> float:
    """Weighted squared-error between DC model probs and market-implied probs.

    Only keys present in *market_probs* are included (mirrors grid-search
    behaviour, so BTTS is skipped automatically when not available).
    """
    return sum(
        weights[k] * (dc_model_probs[k] - market_probs[k]) ** 2
        for k in market_probs
    )
