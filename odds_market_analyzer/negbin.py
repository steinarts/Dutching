"""
Negative Binomial PMF parameterised by mean (mu) and dispersion (k).

variance = mu + mu^2 / k
k -> infinity recovers Poisson.
Lower k = fatter tails (more extreme scores).

Drop-in replacement for poisson.build_score_matrix when overdispersion
is suspected (e.g. high-variance fixtures like Champions League knockouts).
"""
from __future__ import annotations

import math


def negbinPmf(x: int, mu: float, k: float) -> float:
    """P(X=x) for Negative Binomial with mean mu and dispersion k."""
    if mu <= 0.0 or k <= 0.0 or x < 0:
        return 0.0
    logP = (
        math.lgamma(x + k)
        - math.lgamma(k)
        - math.lgamma(x + 1)
        + k * math.log(k / (k + mu))
        + x * math.log(mu / (k + mu))
    )
    return math.exp(logP)


def buildScoreMatrixNb(
    muH: float, muA: float, k: float, maxGoals: int = 10
) -> list[list[float]]:
    """Return matrix[i][j] = P(home=i, away=j) using NegBin marginals.

    Same independence assumption between home and away as poisson.py.
    Compatible with all helpers in poisson_markets.py.
    """
    homeProbs = [negbinPmf(i, muH, k) for i in range(maxGoals + 1)]
    awayProbs = [negbinPmf(j, muA, k) for j in range(maxGoals + 1)]
    return [
        [homeProbs[i] * awayProbs[j] for j in range(maxGoals + 1)]
        for i in range(maxGoals + 1)
    ]
