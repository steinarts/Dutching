"""
Negative Binomial lambda fitting — same loss structure as poisson_fit.py
plus an outer search over the dispersion parameter k.

The mean parameters (muH, muA) are interpreted exactly like lambda_home
and lambda_away in the Poisson fit; only the variance differs.

Strategy
--------
Outer loop: small grid of k values (low k = fat tails, high k ≈ Poisson).
Inner loop: 2D weighted grid search over (muH, muA), reusing the same
loss components as poisson_fit (1X2 + OU2.5 + BTTS + OU-anchor penalty).

Returns the (muH, muA, k) triple with the lowest total loss.
"""
from __future__ import annotations

from odds_market_analyzer.negbin import buildScoreMatrixNb
from odds_market_analyzer.poisson_markets import (
    prob_away_win,
    prob_btts_no,
    prob_btts_yes,
    prob_draw,
    prob_home_win,
    prob_over_25,
    prob_under_25,
)
from odds_market_analyzer.poisson_fit import (
    LA_MAX,
    LA_MIN,
    LH_MAX,
    LH_MIN,
    LT_MAX,
    LT_MIN,
    PENALTY_WEIGHT,
    WEIGHT_1X2,
    WEIGHT_BTTS,
    WEIGHT_OU,
)


# Dispersion grid: low k = strong overdispersion, 1e6 ≈ Poisson.
K_GRID: list[float] = [3.0, 5.0, 8.0, 15.0, 30.0, 1e6]


def fitNegbin(
    marketProbs: dict[str, float],
    step: float = 0.05,
    kGrid: list[float] | None = None,
) -> dict:
    """Fit (muH, muA, k) to de-vigged market probabilities.

    Parameters
    ----------
    marketProbs : dict
        Subset of {'home','draw','away','over25','under25','btts_yes','btts_no'}.
        Whichever keys are present contribute to the loss.
    step : float
        Grid resolution for muH and muA. 0.05 ≈ 4500 grid points per k.
    kGrid : list[float] | None
        Override the default dispersion grid.

    Returns
    -------
    dict with keys: muH, muA, k, lambdaTotal, loss.
    """
    grid = kGrid if kGrid is not None else K_GRID
    lambdaTotalOu = _impliedLambdaTotalFromOu(marketProbs)

    best: dict | None = None
    for k in grid:
        muH = LH_MIN
        while muH <= LH_MAX + 1e-9:
            muA = LA_MIN
            while muA <= LA_MAX + 1e-9:
                lambdaTotal = muH + muA
                if LT_MIN <= lambdaTotal <= LT_MAX:
                    matrix = buildScoreMatrixNb(muH, muA, k)
                    loss = _computeLoss(
                        matrix, lambdaTotal, marketProbs, lambdaTotalOu
                    )
                    if best is None or loss < best["loss"]:
                        best = {
                            "muH": muH,
                            "muA": muA,
                            "k": k,
                            "lambdaTotal": lambdaTotal,
                            "loss": loss,
                        }
                muA += step
            muH += step
    return best  # type: ignore[return-value]


def _computeLoss(
    matrix: list[list[float]],
    lambdaTotal: float,
    mp: dict[str, float],
    lambdaTotalOu: float | None,
) -> float:
    """Sum of squared market-residuals plus optional OU-anchor penalty."""
    loss = 0.0

    if "home" in mp and "draw" in mp and "away" in mp:
        loss += WEIGHT_1X2 * (
            (prob_home_win(matrix) - mp["home"]) ** 2
            + (prob_draw(matrix) - mp["draw"]) ** 2
            + (prob_away_win(matrix) - mp["away"]) ** 2
        )

    if "over25" in mp and "under25" in mp:
        loss += WEIGHT_OU * (
            (prob_over_25(matrix) - mp["over25"]) ** 2
            + (prob_under_25(matrix) - mp["under25"]) ** 2
        )

    if "btts_yes" in mp and "btts_no" in mp:
        loss += WEIGHT_BTTS * (
            (prob_btts_yes(matrix) - mp["btts_yes"]) ** 2
            + (prob_btts_no(matrix) - mp["btts_no"]) ** 2
        )

    if lambdaTotalOu is not None:
        loss += PENALTY_WEIGHT * (lambdaTotal - lambdaTotalOu) ** 2

    return loss


def _impliedLambdaTotalFromOu(mp: dict[str, float]) -> float | None:
    """Crude estimate of lambda_total from the OU2.5 market alone.

    Uses Poisson assumption to invert P(over 2.5) into total mean goals.
    Returns None if OU market is missing.
    """
    if "over25" not in mp:
        return None
    pOver = mp["over25"]
    # Bisection over total lambda; under Poisson, P(over 2.5) is monotone in lt.
    lo, hi = LT_MIN, LT_MAX
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        # symmetric split: assume 50/50 home/away just for the anchor estimate
        matrix = buildScoreMatrixNb(mid * 0.5, mid * 0.5, 1e6)
        if prob_over_25(matrix) < pOver:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)
