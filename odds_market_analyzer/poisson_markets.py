"""
Market probability functions derived from a Poisson score matrix.

All functions accept `matrix` as returned by build_score_matrix and
return float probabilities in [0, 1].

Score matrix convention: matrix[home_goals][away_goals].
"""
from __future__ import annotations


Matrix = list[list[float]]


def prob_home_win(matrix: Matrix) -> float:
    """P(home goals > away goals)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i > j
    )


def prob_draw(matrix: Matrix) -> float:
    """P(home goals == away goals)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i == j
    )


def prob_away_win(matrix: Matrix) -> float:
    """P(home goals < away goals)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i < j
    )


def prob_under_25(matrix: Matrix) -> float:
    """P(total goals <= 2)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i + j <= 2
    )


def prob_over_25(matrix: Matrix) -> float:
    """P(total goals >= 3)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i + j >= 3
    )


def prob_under_15(matrix: Matrix) -> float:
    """P(total goals <= 1)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i + j <= 1
    )


def prob_over_15(matrix: Matrix) -> float:
    """P(total goals >= 2)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i + j >= 2
    )


def prob_under_35(matrix: Matrix) -> float:
    """P(total goals <= 3)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i + j <= 3
    )


def prob_over_35(matrix: Matrix) -> float:
    """P(total goals >= 4)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i + j >= 4
    )


def prob_btts_yes(matrix: Matrix) -> float:
    """P(home >= 1 AND away >= 1)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i >= 1 and j >= 1
    )


def prob_btts_no(matrix: Matrix) -> float:
    """P(home == 0 OR away == 0)."""
    return 1.0 - prob_btts_yes(matrix)


def prob_btts_yes_from_matrix(matrix) -> float:
    """
    Compute BTTS Yes probability from a score probability matrix.

    Accepts both list[list[float]] (Poisson / DC) and numpy ndarrays.
    BTTS Yes = all cells where home_goals >= 1 and away_goals >= 1.
    """
    try:
        rows, cols = matrix.shape
        total = 0.0
        for i in range(1, rows):
            for j in range(1, cols):
                total += float(matrix[i, j])
        return total
    except AttributeError:
        # list-of-lists fallback
        return sum(
            matrix[i][j]
            for i in range(1, len(matrix))
            for j in range(1, len(matrix[i]))
        )


def prob_btts_no_from_matrix(matrix) -> float:
    """
    Compute BTTS No probability from a score probability matrix.

    Accepts both list[list[float]] (Poisson / DC) and numpy ndarrays.
    BTTS No = 1 - BTTS Yes.
    """
    return 1.0 - prob_btts_yes_from_matrix(matrix)


# ── Combo market probabilities ─────────────────────────────────────────────────
# Derived by summing the relevant score cells. Use the DC matrix when available.

def prob_away_win_and_btts(matrix: Matrix) -> float:
    """P(away_goals > home_goals AND home_goals >= 1 AND away_goals >= 1).

    Equivalent to all cells where j > i >= 1.
    """
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(1, n)
        for j in range(i + 1, len(matrix[i]))
    )


def prob_away_win_and_over25(matrix: Matrix) -> float:
    """P(away_goals > home_goals AND total_goals >= 3).

    Equivalent to all cells where j > i and i + j >= 3.
    """
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if j > i and i + j >= 3
    )


def prob_home_win_and_btts(matrix: Matrix) -> float:
    """P(home_goals > away_goals AND home_goals >= 1 AND away_goals >= 1).

    Equivalent to all cells where i > j >= 1.
    """
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(2, n)
        for j in range(1, i)
    )


def prob_home_win_and_over25(matrix: Matrix) -> float:
    """P(home_goals > away_goals AND total_goals >= 3).

    Equivalent to all cells where i > j and i + j >= 3.
    """
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(len(matrix[i]))
        if i > j and i + j >= 3
    )


def prob_correct_score(matrix: Matrix, home: int, away: int) -> float:
    """P(home goals == home AND away goals == away).

    Returns 0.0 if the score is outside the matrix bounds.
    """
    n = len(matrix)
    if home < 0 or away < 0 or home >= n or away >= len(matrix[0]):
        return 0.0
    return matrix[home][away]


# ── Marginal team-goal probabilities ─────────────────────────────────────────
# These are derived from the Poisson score matrix under independence.

def prob_home_scores_zero(matrix: Matrix) -> float:
    """P(home team scores 0 goals) — row-0 marginal of score matrix."""
    return sum(matrix[0][j] for j in range(len(matrix[0])))


def prob_home_scores_2plus(matrix: Matrix) -> float:
    """P(home team scores >= 2 goals)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(2, n)
        for j in range(len(matrix[i]))
    )


def prob_away_scores_zero(matrix: Matrix) -> float:
    """P(away team scores 0 goals) — column-0 marginal of score matrix."""
    return sum(matrix[i][0] for i in range(len(matrix)))


def prob_away_scores_2plus(matrix: Matrix) -> float:
    """P(away team scores >= 2 goals)."""
    n = len(matrix)
    return sum(
        matrix[i][j]
        for i in range(n)
        for j in range(2, len(matrix[i]))
    )
