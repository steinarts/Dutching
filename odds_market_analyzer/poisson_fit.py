"""
Robust weighted Poisson lambda fitting with regularisation and fallback modes.

Fit modes
---------
full      – HUB (1X2) + OU 2.5 + BTTS all present → 2D weighted grid search
hub_ou    – HUB + OU 2.5 present (no BTTS)        → 2D weighted grid search
hub_only  – only HUB present, OU missing           → 1D ratio search, lambda_total = DEFAULT_LT
ou_only   – only OU present, HUB missing           → 1D lambda_total search, ratio = 0.5

Regularisation
--------------
For the 2D modes (full / hub_ou) a soft penalty keeps lambda_total close to the
value implied by the OU 2.5 market alone:

    loss_penalty = PENALTY_WEIGHT * (lambda_total - lambda_total_ou) ** 2

This discourages solutions where the 1X2 and OU markets send conflicting signals
about the expected-goal level, making the fit much more stable against small
odds movements.

Loss components
---------------
loss_1x2     = WEIGHT_1X2  × Σ (model − market)² for {H, D, A}
loss_ou      = WEIGHT_OU   × Σ (model − market)² for {Over2.5, Under2.5}
loss_btts    = WEIGHT_BTTS × Σ (model − market)² for {BTTS_Y, BTTS_N}
loss_penalty = PENALTY_WEIGHT × (lambda_total − lambda_total_ou)²
loss_total   = sum of the above

Parameter bounds
----------------
lambda_home  ∈ [0.20, 3.50]
lambda_away  ∈ [0.20, 3.50]
lambda_total ∈ [1.20, 4.50]
"""
from __future__ import annotations

import math

from odds_market_analyzer.poisson import build_score_matrix
from odds_market_analyzer.poisson_markets import (
    prob_away_win,
    prob_btts_no,
    prob_btts_yes,
    prob_draw,
    prob_home_win,
    prob_over_25,
    prob_under_25,
)


# ── weights ───────────────────────────────────────────────────────────────────

WEIGHT_1X2    = 2.0
WEIGHT_OU     = 2.5
WEIGHT_BTTS   = 1.0
PENALTY_WEIGHT = 0.1  # soft constraint: keeps lambda_total near OU-implied value

# Per-key alias consumed by compute_dc_loss in value_analysis.py.
MARKET_WEIGHTS: dict[str, float] = {
    "home":     WEIGHT_1X2,
    "draw":     WEIGHT_1X2,
    "away":     WEIGHT_1X2,
    "over25":   WEIGHT_OU,
    "under25":  WEIGHT_OU,
    "btts_yes": WEIGHT_BTTS,
    "btts_no":  WEIGHT_BTTS,
}

# ── parameter bounds ──────────────────────────────────────────────────────────

LH_MIN, LH_MAX = 0.20, 3.50
LA_MIN, LA_MAX = 0.20, 3.50
LT_MIN, LT_MAX = 1.20, 4.50

DEFAULT_LT    = 2.50   # prior when OU market unavailable
DEFAULT_RATIO = 0.50   # prior when HUB market unavailable (home expected-goals share)


# ── internal helpers ──────────────────────────────────────────────────────────

def _remove_vig_group(odds_group: list[float]) -> list[float]:
    """Return fair probabilities for a group of mutually exclusive outcomes.

    fair_p[i] = (1/odds[i]) / Σ(1/odds[j])
    """
    inv = [1.0 / o for o in odds_group]
    total = sum(inv)
    if total == 0.0:
        return [1.0 / len(inv)] * len(inv)
    return [v / total for v in inv]


def _prob_over_25_total(lambda_total: float) -> float:
    """P(total goals ≥ 3) via Poisson(lambda_total).

    Valid because the sum of two independent Poisson variates is itself Poisson
    with the summed rate.  P(X ≤ 2) = e^{-L}(1 + L + L²/2).
    """
    L = lambda_total
    return 1.0 - math.exp(-L) * (1.0 + L + L * L / 2.0)


def _find_lambda_total_from_ou(p_over25: float, step: float) -> float:
    """1D search for lambda_total best matching the OU 2.5 implied probability."""
    n = round((LT_MAX - LT_MIN) / step)
    best_lt, best_loss = DEFAULT_LT, float("inf")
    for i in range(n + 1):
        lt = LT_MIN + i * step
        loss = (_prob_over_25_total(lt) - p_over25) ** 2
        if loss < best_loss:
            best_loss = loss
            best_lt = lt
    return best_lt


def _components(
    m: list[list[float]],
    market_probs: dict[str, float],
    lambda_total: float,
    lambda_total_ou: float,
    include_btts: bool,
) -> dict[str, float]:
    """Compute all loss components for one score matrix."""
    loss_1x2 = 0.0
    if "home" in market_probs:
        loss_1x2 = WEIGHT_1X2 * (
            (prob_home_win(m) - market_probs["home"]) ** 2
            + (prob_draw(m)    - market_probs["draw"]) ** 2
            + (prob_away_win(m) - market_probs["away"]) ** 2
        )

    loss_ou = 0.0
    if "over25" in market_probs:
        loss_ou = WEIGHT_OU * (
            (prob_over_25(m)  - market_probs["over25"])  ** 2
            + (prob_under_25(m) - market_probs["under25"]) ** 2
        )

    loss_btts = 0.0
    if include_btts and "btts_yes" in market_probs:
        loss_btts = WEIGHT_BTTS * (
            (prob_btts_yes(m) - market_probs["btts_yes"]) ** 2
            + (prob_btts_no(m)  - market_probs["btts_no"])  ** 2
        )

    loss_penalty = PENALTY_WEIGHT * (lambda_total - lambda_total_ou) ** 2
    loss_total   = loss_1x2 + loss_ou + loss_btts + loss_penalty

    return {
        "loss_1x2":     loss_1x2,
        "loss_ou":      loss_ou,
        "loss_btts":    loss_btts,
        "loss_penalty": loss_penalty,
        "loss_total":   loss_total,
    }


# ── public API ────────────────────────────────────────────────────────────────

def fit_lambdas(
    home_odds:      float | None = None,
    draw_odds:      float | None = None,
    away_odds:      float | None = None,
    over25_odds:    float | None = None,
    under25_odds:   float | None = None,
    btts_yes_odds:  float | None = None,
    btts_no_odds:   float | None = None,
    step:           float = 0.05,
) -> tuple[float, float, dict]:
    """Fit (lambda_home, lambda_away) via weighted grid search with regularisation.

    Parameters
    ----------
    home_odds, draw_odds, away_odds : float | None
        Raw bookmaker odds for the 1X2 (HUB) market.  Pass None when the
        market is absent or suspended.
    over25_odds, under25_odds : float | None
        Raw bookmaker odds for the Over/Under 2.5 goals market.
    btts_yes_odds, btts_no_odds : float | None
        Raw bookmaker odds for the BTTS market.  Included in market_probs for
        reporting but only used in the loss when both are present.
    step : float
        Grid resolution for lambda searches.

    Returns
    -------
    (lambda_home, lambda_away, info)

    info keys
    ---------
    loss           – loss_total (backward-compat alias)
    fit_mode       – one of: "full", "hub_ou", "hub_only", "ou_only"
    loss_1x2       – weighted 1X2 squared-error component
    loss_ou        – weighted OU squared-error component
    loss_btts      – weighted BTTS squared-error component
    loss_penalty   – regularisation penalty
    loss_total     – sum of the above
    lambda_total_ou – lambda_total implied by OU market (or DEFAULT_LT)
    market_probs   – vig-removed target probabilities
    model_probs    – full model probabilities at best-fit lambdas
    """
    # ── detect available markets ──────────────────────────────────────────────
    def _valid(o: float | None) -> bool:
        return o is not None and o > 1.0

    has_1x2  = _valid(home_odds) and _valid(draw_odds) and _valid(away_odds)
    has_ou   = _valid(over25_odds) and _valid(under25_odds)
    has_btts = _valid(btts_yes_odds) and _valid(btts_no_odds)

    if not has_1x2 and not has_ou:
        raise ValueError(
            "fit_lambdas requires at least the HUB (1X2) or the OU 2.5 market."
        )

    # ── fit mode ──────────────────────────────────────────────────────────────
    if has_1x2 and has_ou and has_btts:
        fit_mode = "full"
    elif has_1x2 and has_ou:
        fit_mode = "hub_ou"
    elif has_1x2:
        fit_mode = "hub_only"
    else:
        fit_mode = "ou_only"

    # ── vig removal ───────────────────────────────────────────────────────────
    market_probs: dict[str, float] = {}
    if has_1x2:
        p_h, p_d, p_a = _remove_vig_group([home_odds, draw_odds, away_odds])
        market_probs.update({"home": p_h, "draw": p_d, "away": p_a})
    if has_ou:
        p_o, p_u = _remove_vig_group([over25_odds, under25_odds])
        market_probs.update({"over25": p_o, "under25": p_u})
    if has_btts:
        p_by, p_bn = _remove_vig_group([btts_yes_odds, btts_no_odds])
        market_probs.update({"btts_yes": p_by, "btts_no": p_bn})

    # ── OU-implied lambda_total (regularisation anchor) ───────────────────────
    lambda_total_ou = (
        _find_lambda_total_from_ou(market_probs["over25"], step)
        if has_ou
        else DEFAULT_LT
    )

    # ── sensible starting defaults ────────────────────────────────────────────
    best_lh   = lambda_total_ou * DEFAULT_RATIO
    best_la   = lambda_total_ou * (1.0 - DEFAULT_RATIO)
    best_comp: dict[str, float] = {
        "loss_1x2": 0.0, "loss_ou": 0.0, "loss_btts": 0.0,
        "loss_penalty": 0.0, "loss_total": float("inf"),
    }

    # ── ou_only: 1D lambda_total search, ratio fixed at DEFAULT_RATIO ─────────
    if fit_mode == "ou_only":
        n = round((LT_MAX - LT_MIN) / step)
        for i in range(n + 1):
            lt = LT_MIN + i * step
            lh = lt * DEFAULT_RATIO
            la = lt * (1.0 - DEFAULT_RATIO)
            if lh < LH_MIN or la < LA_MIN:
                continue
            comp = _components(
                build_score_matrix(lh, la),
                market_probs, lt, lambda_total_ou, False,
            )
            if comp["loss_total"] < best_comp["loss_total"]:
                best_lh, best_la, best_comp = lh, la, comp

    # ── hub_only: 1D ratio search, lambda_total fixed at DEFAULT_LT ──────────
    elif fit_mode == "hub_only":
        lt       = DEFAULT_LT
        r_min    = LH_MIN / lt          # smallest ratio keeping lh ≥ LH_MIN
        r_max    = 1.0 - LA_MIN / lt    # largest  ratio keeping la ≥ LA_MIN
        r_step   = 0.005
        n        = round((r_max - r_min) / r_step)
        for j in range(n + 1):
            ratio = r_min + j * r_step
            if ratio > r_max:
                break
            comp = _components(
                build_score_matrix(lt * ratio, lt * (1.0 - ratio)),
                market_probs, lt, lambda_total_ou, False,
            )
            if comp["loss_total"] < best_comp["loss_total"]:
                best_lh = lt * ratio
                best_la = lt * (1.0 - ratio)
                best_comp = comp

    # ── full / hub_ou: 2D grid search with regularisation ────────────────────
    else:
        include_btts = fit_mode == "full"
        n = round((LH_MAX - LH_MIN) / step)
        lam_values = [LH_MIN + i * step for i in range(n + 1)]
        for lh in lam_values:
            for la in lam_values:
                lt = lh + la
                if lt < LT_MIN or lt > LT_MAX:
                    continue
                comp = _components(
                    build_score_matrix(lh, la),
                    market_probs, lt, lambda_total_ou, include_btts,
                )
                if comp["loss_total"] < best_comp["loss_total"]:
                    best_lh, best_la, best_comp = lh, la, comp

    # ── full model probabilities at best-fit lambdas ──────────────────────────
    m_final = build_score_matrix(best_lh, best_la)
    model_probs: dict[str, float] = {
        "home":     prob_home_win(m_final),
        "draw":     prob_draw(m_final),
        "away":     prob_away_win(m_final),
        "over25":   prob_over_25(m_final),
        "under25":  prob_under_25(m_final),
        "btts_yes": prob_btts_yes(m_final),
        "btts_no":  prob_btts_no(m_final),
    }

    info: dict = {
        "loss":           best_comp["loss_total"],   # backward-compat key
        "fit_mode":       fit_mode,
        "loss_1x2":       best_comp["loss_1x2"],
        "loss_ou":        best_comp["loss_ou"],
        "loss_btts":      best_comp["loss_btts"],
        "loss_penalty":   best_comp["loss_penalty"],
        "loss_total":     best_comp["loss_total"],
        "lambda_total_ou": lambda_total_ou,
        "market_probs":   market_probs,
        "model_probs":    model_probs,
    }
    return best_lh, best_la, info
