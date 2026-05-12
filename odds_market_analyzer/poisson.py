"""
Pure Poisson math — no project dependencies.

Terminology
-----------
lh  : lambda_home — expected goals scored by the home team
la  : lambda_away — expected goals scored by the away team

build_score_matrix returns matrix[i][j] = P(home=i, away=j).
Home and away scores are assumed independent (pure Poisson; no Dixon-Coles).
"""
import math


def poisson_pmf(k: int, lam: float) -> float:
    """P(X=k) for Poisson(lam).

    Returns 0.0 for lam <= 0 or k < 0.
    """
    if lam <= 0.0 or k < 0:
        return 0.0
    return (lam ** k) * math.exp(-lam) / math.factorial(k)


def build_score_matrix(
    lh: float, la: float, max_goals: int = 10
) -> list[list[float]]:
    """Return matrix[i][j] = P(home=i, away=j) for i,j in [0, max_goals].

    Assumes independence: P(i, j) = Poisson(lh, i) * Poisson(la, j).
    The matrix covers scores from 0-0 up to max_goals-max_goals.
    Probability mass beyond max_goals is truncated (sum < 1 for high lambdas).

    Parameters
    ----------
    lh : float
        Expected home goals (lambda_home).
    la : float
        Expected away goals (lambda_away).
    max_goals : int
        Inclusive upper bound for goals per team. Default 10 captures
        > 99.999% of the distribution for typical football lambdas.

    Returns
    -------
    list[list[float]]
        Outer index = home goals (0..max_goals),
        inner index = away goals (0..max_goals).
    """
    home_probs = [poisson_pmf(i, lh) for i in range(max_goals + 1)]
    away_probs = [poisson_pmf(j, la) for j in range(max_goals + 1)]
    return [
        [home_probs[i] * away_probs[j] for j in range(max_goals + 1)]
        for i in range(max_goals + 1)
    ]
