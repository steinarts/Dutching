"""
Poisson-based value detection for NT betting markets.

Required markets to fit the model
----------------------------------
At least ONE of the following must be present; having both is preferred:
  HUB  – standalone 1X2 (H / D / A, all three selections active)
  OU 2.5 – Over/Under 2.5 goals (both selections active)

Optional markets
----------------
  BTTS – Both Teams To Score (Ja / Nei) — included when present

Fallback fit modes (see poisson_fit.fit_lambdas)
-------------------------------------------------
  full      – HUB + OU 2.5 + BTTS
  hub_ou    – HUB + OU 2.5
  hub_only  – HUB only; lambda_total fixed at 2.5
  ou_only   – OU 2.5 only; team ratio fixed at 0.5

Returns None only when BOTH HUB and OU 2.5 are missing/suspended.

Workflow
--------
1. Extract 1X2 odds from the HUB market (standalone H/D/A market).
2. Extract OU 2.5 odds from the dedicated OU market.
3. Optionally extract BTTS odds if the market is present.
4. Fit lambda_home / lambda_away via grid search (poisson_fit.fit_lambdas).
5. Build score matrix from fitted lambdas.
6. Compute top N most-probable correct scores.
7. Compare model fair odds against bookmaker odds for:
   - Every CS selection in the CS market.
   - Each OU selection (Over / Under) for lines 1.5, 2.5, 3.5.
   - Each BTTS selection (Yes / No) if market present.
   - Each HUB 1X2 selection (Home / Draw / Away).
8. Return a result dict (may contain empty findings list), or None if fitting
   cannot proceed due to missing required markets.

Return structure
----------------
None  – missing HUB or OU 2.5 market (see get_skip_reason)

dict:
  "findings"    : list[dict]             – value findings (may be empty)
  "lambda_home" : float
  "lambda_away" : float
  "fit_loss"    : float
  "market_probs": dict                   – vig-removed target probabilities
  "model_probs" : dict                   – Poisson model probabilities at best fit
  "top_scores"  : list[tuple[int,int,float]]  – (home, away, prob) top N scores
  "cs_scan"     : list[dict]                  – all CS selections with model eval,
                                                sorted by edge desc (no min_edge filter)
  "cs_findings" : list[dict]                  – filtered CS value bets, sorted by EV desc
                                                (model_prob >= 0.04, fair_odds <= 25,
                                                 bookmaker_odds <= 50, edge >= 0)

Each finding dict keys
----------------------
event_id, event_name, lambda_home, lambda_away, fit_loss,
market_name, selection_name, bookmaker_odds, model_prob, fair_odds, edge
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from odds_market_analyzer.dixon_coles import (
    DC_DEFAULT_RHO,
    build_dc_score_matrix,
    compute_dc_loss,
)
from odds_market_analyzer.poisson import build_score_matrix
from odds_market_analyzer.poisson_fit import fit_lambdas, MARKET_WEIGHTS
from odds_market_analyzer.poisson_markets import (
    prob_away_scores_zero,
    prob_away_scores_2plus,
    prob_away_win,
    prob_away_win_and_btts,
    prob_away_win_and_over25,
    prob_btts_no,
    prob_btts_yes,
    prob_btts_yes_from_matrix,
    prob_btts_no_from_matrix,
    prob_correct_score,
    prob_draw,
    prob_home_scores_zero,
    prob_home_scores_2plus,
    prob_home_win,
    prob_home_win_and_btts,
    prob_home_win_and_over25,
    prob_over_15,
    prob_over_25,
    prob_over_35,
    prob_under_15,
    prob_under_25,
    prob_under_35,
)
from score_parser import get_scored_cs_selections
from odds_market_analyzer.bet_classifier import (
    classify_bet_realistic,
    classify_btts_no_candidate,
    classify_under35_candidate,
    bet_score as _bet_score,
    matrix_entropy,
    NOTABLE,
)

if TYPE_CHECKING:
    from models import Event, Market


# Mapping: OU line string → (over_prob_fn, under_prob_fn)
_OU_PROB_FNS = {
    "1.5": (prob_over_15, prob_under_15),
    "2.5": (prob_over_25, prob_under_25),
    "3.5": (prob_over_35, prob_under_35),
}


# ── helpers ───────────────────────────────────────────────────────────────────

def remove_vig(odds_list: list[float]) -> list[float]:
    """Normalise raw bookmaker odds to fair odds.

    Steps: compute implied prob per selection, normalise so they sum to 1,
    return fair odds = 1 / fair_prob for each selection.
    Returns the original list unchanged if any odds <= 1.0.
    """
    if not odds_list or any(o <= 1.0 for o in odds_list):
        return odds_list
    inv = [1.0 / o for o in odds_list]
    total = sum(inv)
    fair_probs = [v / total for v in inv]
    return [1.0 / p for p in fair_probs]


def fair_odds(prob: float) -> float:
    """Return 1 / prob. Returns float('inf') for prob == 0."""
    if prob <= 0.0:
        return float("inf")
    return 1.0 / prob


# ── diagnostic ────────────────────────────────────────────────────────────────

def get_skip_reason(markets: list["Market"]) -> str | None:
    """Return a human-readable description of why this event cannot be analysed.

    Returns None when at least one of HUB or OU 2.5 has valid odds — partial
    data is handled by fit_lambdas fallback modes.
    Returns a non-None string only when *both* are missing/suspended, because
    then fit_lambdas cannot be called at all.
    """
    hub_ok = False
    hub_markets = [m for m in markets if m.market_type_key == "HUB"]
    if hub_markets:
        have = {
            sel.selection_value
            for sel in hub_markets[0].selections
            if sel.odds > 1.0 and sel.selection_value in ("H", "D", "A")
        }
        hub_ok = len(have) == 3

    ou_ok = False
    ou25 = [m for m in markets if m.market_type_key == "OU" and "2.5" in m.market_name]
    if ou25:
        names = [s.selection_name.lower() for s in ou25[0].selections if s.odds > 1.0]
        ou_ok = any("over" in n for n in names) and any("under" in n for n in names)

    if hub_ok or ou_ok:
        return None

    reasons: list[str] = []
    if not hub_markets:
        reasons.append("HUB missing")
    else:
        reasons.append("HUB suspended")
    if not ou25:
        reasons.append("OU 2.5 missing")
    else:
        reasons.append("OU 2.5 suspended")
    return ", ".join(reasons)


# ── internal market extraction ────────────────────────────────────────────────

def _extract_1x2(markets: list["Market"]) -> tuple[float, float, float] | None:
    """Return (home_odds, draw_odds, away_odds) directly from the HUB market.

    The HUB market is NT's standalone 1X2 market with exactly three selections
    carrying selectionValue "H", "D", "A".  Returns None if the market is
    absent or any of the three selections has suspended odds (<= 1.0).
    """
    hub_markets = [m for m in markets if m.market_type_key == "HUB"]
    if not hub_markets:
        return None

    market = hub_markets[0]
    odds: dict[str, float] = {}
    for sel in market.selections:
        if sel.selection_value in ("H", "D", "A") and sel.odds > 1.0:
            odds[sel.selection_value] = sel.odds

    if len(odds) < 3:
        return None

    return odds["H"], odds["D"], odds["A"]


def _extract_ou25(markets: list["Market"]) -> tuple[float, float] | None:
    """Return (over25_odds, under25_odds) from the OU 2.5 market, or None."""
    candidates = [
        m for m in markets
        if m.market_type_key == "OU" and "2.5" in m.market_name
    ]
    if not candidates:
        return None

    market = candidates[0]
    over_sel = next(
        (s for s in market.selections
         if "over" in s.selection_name.lower() and s.odds > 1.0),
        None,
    )
    under_sel = next(
        (s for s in market.selections
         if "under" in s.selection_name.lower() and s.odds > 1.0),
        None,
    )
    if not over_sel or not under_sel:
        return None
    return over_sel.odds, under_sel.odds


def _extract_btts(markets: list["Market"]) -> tuple[float, float] | None:
    """Return (btts_yes_odds, btts_no_odds) from the BTTS market, or None."""
    candidates = [m for m in markets if m.market_type_key == "BTTS"]
    if not candidates:
        return None

    market = candidates[0]
    yes_sel = next(
        (s for s in market.selections
         if s.selection_name.strip().lower() in ("ja", "yes") and s.odds > 1.0),
        None,
    )
    no_sel = next(
        (s for s in market.selections
         if s.selection_name.strip().lower() in ("nei", "no") and s.odds > 1.0),
        None,
    )
    if not yes_sel or not no_sel:
        return None
    return yes_sel.odds, no_sel.odds


# ── main analysis function ────────────────────────────────────────────────────

def analyze_event_value(
    event: "Event",
    markets: list["Market"],
    min_edge: float = 0.02,
    step: float = 0.05,
) -> dict | None:
    """Run Poisson value analysis for a single event.

    Parameters
    ----------
    event    : Event dataclass
    markets  : All markets for this event (market_type_key must already be set)
    min_edge : Minimum edge threshold (fractional, e.g. 0.02 = 2%)
    step     : Lambda grid step for fit_lambdas

    Returns
    -------
    None if required markets (HUB / OU 2.5) are missing or suspended.

    dict with keys:
      "findings"    : list of value finding dicts (may be empty)
      "lambda_home" : fitted lambda_home
      "lambda_away" : fitted lambda_away
      "fit_loss"    : squared-error loss at best fit
      "market_probs": vig-removed target probabilities (5 or 7 keys)
      "model_probs" : Poisson model probabilities at best fit (7 keys)
      "top_scores"  : list of (home, away, prob) for top 5 most likely scores
      "cs_scan"     : list of dicts for all CS selections (no min_edge filter),
                      sorted by edge desc — keys: selection_name, bookmaker_odds,
                      model_prob, fair_odds, edge
      "cs_findings" : filtered CS value bets (model_prob>=0.04, fair_odds<=25,
                      bookmaker_odds<=50, edge>=0), sorted by EV desc
    """
    # ── 1. Extract available market odds — optional individually ─────────────
    x12 = _extract_1x2(markets)
    home_odds, draw_odds, away_odds = x12 if x12 else (None, None, None)

    ou = _extract_ou25(markets)
    over25_odds, under25_odds = ou if ou else (None, None)

    # Return None only when *neither* market can anchor the fit.
    if x12 is None and ou is None:
        return None

    # BTTS is optional — included in the loss when available.
    btts = _extract_btts(markets)
    btts_yes_odds = btts[0] if btts else None
    btts_no_odds  = btts[1] if btts else None

    # ── 2. Fit lambdas ────────────────────────────────────────────────────────
    lh, la, info = fit_lambdas(
        home_odds=home_odds,
        draw_odds=draw_odds,
        away_odds=away_odds,
        over25_odds=over25_odds,
        under25_odds=under25_odds,
        btts_yes_odds=btts_yes_odds,
        btts_no_odds=btts_no_odds,
        step=step,
    )

    fit_loss = info["loss"]

    # ── 3. Build score matrices ───────────────────────────────────────────────
    matrix = build_score_matrix(lh, la)

    # ── 3b. Dixon-Coles adjusted matrix (fixed rho) ──────────────────────────
    dc_rho = DC_DEFAULT_RHO
    dc_matrix = build_dc_score_matrix(matrix, lh, la, rho=dc_rho)

    # Recompute the same market probability keys from the DC matrix.
    dc_model_probs_all: dict[str, float] = {
        "home":     prob_home_win(dc_matrix),
        "draw":     prob_draw(dc_matrix),
        "away":     prob_away_win(dc_matrix),
        "over25":   prob_over_25(dc_matrix),
        "under25":  prob_under_25(dc_matrix),
        "btts_yes": prob_btts_yes(dc_matrix),
        "btts_no":  prob_btts_no(dc_matrix),
    }

    # DC loss uses the same market_probs targets and weights as the grid search.
    dc_fit_loss = compute_dc_loss(dc_model_probs_all, info["market_probs"], MARKET_WEIGHTS)

    dc_marginal_probs: dict[str, float] = {
        "home_scores_0":    prob_home_scores_zero(dc_matrix),
        "home_scores_2plus": prob_home_scores_2plus(dc_matrix),
        "away_scores_0":    prob_away_scores_zero(dc_matrix),
        "away_scores_2plus": prob_away_scores_2plus(dc_matrix),
    }

    # ── 4. Top correct scores ─────────────────────────────────────────────────
    n = len(matrix)
    all_scores = [
        (i, j, matrix[i][j])
        for i in range(n)
        for j in range(len(matrix[i]))
    ]
    all_scores.sort(key=lambda x: x[2], reverse=True)
    top_scores = all_scores[:5]

    # DC top scores — same ranking but from the DC-adjusted matrix.
    dc_all_scores = [
        (i, j, dc_matrix[i][j])
        for i in range(n)
        for j in range(len(dc_matrix[i]))
    ]
    dc_all_scores.sort(key=lambda x: x[2], reverse=True)
    dc_top_scores = dc_all_scores[:5]

    findings: list[dict] = []

    # Entropy of the DC-preferred matrix — used by the bet classifier for CS.
    entropy_dc = matrix_entropy(dc_matrix)

    def _add_finding(
        market_name: str,
        selection_name: str,
        bookie_odds: float,
        model_prob: float,
        market_type: str,
        heuristic_label: str = "",
    ) -> None:
        if model_prob <= 0.0 or bookie_odds <= 1.0:
            return
        fo = fair_odds(model_prob)
        edge = (bookie_odds / fo) - 1.0
        classification = classify_bet_realistic(
            market_type=market_type,
            edge=edge,
            model_prob=model_prob,
            odds=bookie_odds,
            loss_dc=dc_fit_loss,
            entropy=entropy_dc,
        )
        if classification not in NOTABLE:
            return
        findings.append(
            {
                "event_id": event.event_id,
                "event_name": event.event_name,
                "lambda_home": lh,
                "lambda_away": la,
                "fit_loss": fit_loss,
                "market_name": market_name,
                "selection_name": selection_name,
                "bookmaker_odds": bookie_odds,
                "model_prob": model_prob,
                "fair_odds": fo,
                "edge": edge,
                "classification": classification,
                "bet_score": _bet_score(edge, model_prob),
                "heuristic_label": heuristic_label,
            }
        )

    # ── 5. CS selections ──────────────────────────────────────────────────────
    # cs_scan collects ALL CS selections (no edge threshold) for the scan table.
    # CS is shown in its own dedicated scan table, not in the general findings list.
    cs_scan: list[dict] = []
    cs_markets = [m for m in markets if m.market_type_key == "CS"]
    for cs_market in cs_markets:
        for sel, h, a in get_scored_cs_selections(cs_market):
            mp = prob_correct_score(matrix, h, a)
            if mp <= 0.0 or sel.odds <= 1.0:
                continue
            fo = fair_odds(mp)
            edge = (sel.odds / fo) - 1.0
            cs_scan.append({
                "selection_name": sel.selection_name,
                "bookmaker_odds": sel.odds,
                "model_prob": mp,
                "fair_odds": fo,
                "edge": edge,
            })
    cs_scan.sort(key=lambda x: x["edge"], reverse=True)

    # cs_findings: actionable subset — plausible scorelines only.
    # Ranked by score = prob * EV, which balances probability and edge
    # (downweights high-edge longshots with low model probability).
    cs_findings = [
        row for row in cs_scan
        if row["model_prob"] >= 0.05
        and row["fair_odds"] <= 25.0
        and row["bookmaker_odds"] <= 50.0
        and 0.0 <= row["edge"] <= 2.0
    ]
    cs_findings.sort(
        key=lambda x: x["model_prob"] * (x["bookmaker_odds"] * x["model_prob"] - 1),
        reverse=True,
    )

    # DC CS scan — same selections evaluated against the DC-adjusted matrix.
    dc_cs_scan: list[dict] = []
    for cs_market in cs_markets:
        for sel, h, a in get_scored_cs_selections(cs_market):
            mp = prob_correct_score(dc_matrix, h, a)
            if mp <= 0.0 or sel.odds <= 1.0:
                continue
            fo = fair_odds(mp)
            edge = (sel.odds / fo) - 1.0
            dc_cs_scan.append({
                "selection_name": sel.selection_name,
                "bookmaker_odds": sel.odds,
                "model_prob": mp,
                "fair_odds": fo,
                "edge": edge,
            })
    dc_cs_scan.sort(key=lambda x: x["edge"], reverse=True)

    dc_cs_findings = [
        row for row in dc_cs_scan
        if row["model_prob"] >= 0.05
        and row["fair_odds"] <= 25.0
        and row["bookmaker_odds"] <= 50.0
        and 0.0 <= row["edge"] <= 2.0
    ]
    dc_cs_findings.sort(
        key=lambda x: x["model_prob"] * (x["bookmaker_odds"] * x["model_prob"] - 1),
        reverse=True,
    )

    # ── 6. OU selections (all available lines: 1.5, 2.5, 3.5) ────────────────
    for line, (over_fn, under_fn) in _OU_PROB_FNS.items():
        ou_markets = [
            m for m in markets
            if m.market_type_key == "OU" and line in m.market_name
        ]
        for ou_market in ou_markets:
            for sel in ou_market.selections:
                if sel.odds <= 1.0:
                    continue
                name_lower = sel.selection_name.lower()
                if "over" in name_lower:
                    _add_finding(ou_market.market_name, sel.selection_name, sel.odds, over_fn(matrix), "OU")
                elif "under" in name_lower:
                    mp_under = under_fn(matrix)
                    h_lbl = ""
                    if line == "3.5":
                        fo_u35 = fair_odds(mp_under)
                        edge_u35 = (sel.odds / fo_u35) - 1.0
                        h_lbl = classify_under35_candidate(lh, la, edge_u35, sel.odds)
                    _add_finding(ou_market.market_name, sel.selection_name, sel.odds, mp_under, "OU", h_lbl)

    # ── 7. BTTS selections (DC matrix preferred) ─────────────────────────────
    # BTTS Yes/No probabilities are derived from the DC matrix, which adjusts
    # low-score cells and is more realistic than raw Poisson for these outcomes.
    btts_dc_yes_prob = prob_btts_yes_from_matrix(dc_matrix)
    btts_dc_no_prob  = prob_btts_no_from_matrix(dc_matrix)

    # Build a full analysis dict for the BTTS market (used for printing & DB).
    btts_dc_analysis: dict | None = None
    if btts:
        def _btts_side(model_prob: float, bookie_ods: float | None) -> dict:
            fo = fair_odds(model_prob)
            edge = (bookie_ods * model_prob - 1.0) if bookie_ods and bookie_ods > 1.0 else None
            return {
                "model_prob":  round(model_prob, 6),
                "fair_odds":   round(fo, 3),
                "bookie_odds": bookie_ods,
                "bookie_prob": round(1.0 / bookie_ods, 6) if bookie_ods and bookie_ods > 1.0 else None,
                "edge":        round(edge, 6) if edge is not None else None,
            }
        btts_dc_analysis = {
            "yes": _btts_side(btts_dc_yes_prob, btts_yes_odds),
            "no":  _btts_side(btts_dc_no_prob,  btts_no_odds),
        }

    btts_markets = [m for m in markets if m.market_type_key == "BTTS"]
    for btts_market in btts_markets:
        for sel in btts_market.selections:
            if sel.odds <= 1.0:
                continue
            name_lower = sel.selection_name.strip().lower()
            if name_lower in ("ja", "yes"):
                _add_finding(btts_market.market_name, sel.selection_name, sel.odds, btts_dc_yes_prob, "BTTS")
            elif name_lower in ("nei", "no"):
                fo_no = fair_odds(btts_dc_no_prob)
                edge_no = (sel.odds / fo_no) - 1.0
                h_lbl = classify_btts_no_candidate(lh, la, edge_no, sel.odds)
                _add_finding(btts_market.market_name, sel.selection_name, sel.odds, btts_dc_no_prob, "BTTS", h_lbl)

    # ── 8. HUB 1X2 selections ─────────────────────────────────────────────────
    hub_markets = [m for m in markets if m.market_type_key == "HUB"]
    model_1x2 = {
        "H": prob_home_win(matrix),
        "D": prob_draw(matrix),
        "A": prob_away_win(matrix),
    }
    for m in hub_markets:
        for sel in m.selections:
            if sel.odds <= 1.0 or sel.selection_value not in model_1x2:
                continue
            _add_finding(m.market_name, sel.selection_name, sel.odds, model_1x2[sel.selection_value], "HUB")

    # ── 9. Combo market probabilities (DC matrix) ─────────────────────────────
    # Look up real bookmaker odds for NT combo markets where available:
    #   RESULT_OU ("HUB og antall mål"): selection_value H/A + "over" in name, 2.5 line.
    #   UNKNOWN   ("HUB & begge lag scorer"): selection_value H/A + "og ja" in name.
    _combo_bookie: dict[str, float | None] = {
        k: None for k in ("home_win_and_over25", "away_win_and_over25",
                           "home_win_and_btts", "away_win_and_btts")
    }
    _combo_market_name: dict[str, str] = {}
    _combo_sel_name: dict[str, str] = {}

    for m in markets:
        if m.market_type_key == "RESULT_OU" and "2.5" in m.market_name:
            for sel in m.selections:
                if sel.odds <= 1.0:
                    continue
                nl = sel.selection_name.lower()
                if sel.selection_value == "H" and "over" in nl:
                    _combo_bookie["home_win_and_over25"] = sel.odds
                    _combo_market_name["home_win_and_over25"] = m.market_name
                    _combo_sel_name["home_win_and_over25"] = sel.selection_name
                elif sel.selection_value == "A" and "over" in nl:
                    _combo_bookie["away_win_and_over25"] = sel.odds
                    _combo_market_name["away_win_and_over25"] = m.market_name
                    _combo_sel_name["away_win_and_over25"] = sel.selection_name
        elif m.market_type_key == "UNKNOWN":
            mnl = m.market_name.lower()
            if "begge lag" in mnl and "hub" in mnl:
                for sel in m.selections:
                    if sel.odds <= 1.0:
                        continue
                    nl = sel.selection_name.lower()
                    if sel.selection_value == "H" and "og ja" in nl:
                        _combo_bookie["home_win_and_btts"] = sel.odds
                        _combo_market_name["home_win_and_btts"] = m.market_name
                        _combo_sel_name["home_win_and_btts"] = sel.selection_name
                    elif sel.selection_value == "A" and "og ja" in nl:
                        _combo_bookie["away_win_and_btts"] = sel.odds
                        _combo_market_name["away_win_and_btts"] = m.market_name
                        _combo_sel_name["away_win_and_btts"] = sel.selection_name

    def _combo_entry(model_prob: float, bookie_odds: float | None = None) -> dict:
        fo = fair_odds(model_prob)
        edge = (bookie_odds * model_prob - 1.0) if bookie_odds and bookie_odds > 1.0 else None
        return {
            "model_prob":  round(model_prob, 6),
            "fair_odds":   round(fo, 4),
            "bookie_odds": bookie_odds,
            "edge":        round(edge, 6) if edge is not None else None,
        }

    _combo_probs = {
        "away_win_and_btts":   prob_away_win_and_btts(dc_matrix),
        "away_win_and_over25": prob_away_win_and_over25(dc_matrix),
        "home_win_and_btts":   prob_home_win_and_btts(dc_matrix),
        "home_win_and_over25": prob_home_win_and_over25(dc_matrix),
    }
    combo_analysis: dict[str, dict] = {
        k: _combo_entry(prob, _combo_bookie[k])
        for k, prob in _combo_probs.items()
    }

    # Add combo findings when bookmaker odds are available.
    for key, prob in _combo_probs.items():
        if _combo_bookie[key] is None:
            continue
        _add_finding(
            _combo_market_name[key],
            _combo_sel_name[key],
            _combo_bookie[key],
            prob,
            "COMBO",
        )

    return {
        "findings": findings,
        "lambda_home": lh,
        "lambda_away": la,
        "lambda_total": lh + la,
        "fit_loss": fit_loss,
        "fit_mode":     info["fit_mode"],
        "loss_1x2":     info["loss_1x2"],
        "loss_ou":      info["loss_ou"],
        "loss_btts":    info["loss_btts"],
        "loss_penalty": info["loss_penalty"],
        "market_probs": info["market_probs"],
        "model_probs": info["model_probs"],
        "top_scores": top_scores,
        "cs_scan": cs_scan,
        "cs_findings": cs_findings,
        "marginal_probs": {
            "home_scores_0": prob_home_scores_zero(matrix),
            "home_scores_2plus": prob_home_scores_2plus(matrix),
            "away_scores_0": prob_away_scores_zero(matrix),
            "away_scores_2plus": prob_away_scores_2plus(matrix),
        },
        # Raw score matrices (returned so callers can run further analysis without
        # rebuilding them — e.g. entropy, heatmaps).
        "matrix": matrix,
        "dc_matrix": dc_matrix,
        # Entropy of the DC matrix (used by bet classifier; exposed for callers).
        "entropy_dc": entropy_dc,
        # Dixon-Coles adjusted results (fixed rho).
        "dc_rho": dc_rho,
        "dc_fit_loss": dc_fit_loss,
        "dc_model_probs": dc_model_probs_all,
        "dc_top_scores": dc_top_scores,
        "dc_marginal_probs": dc_marginal_probs,
        "dc_cs_scan": dc_cs_scan,
        "dc_cs_findings": dc_cs_findings,
        # BTTS analysis from the DC matrix (None when BTTS market not available).
        "btts_dc_yes_prob":  btts_dc_yes_prob,
        "btts_dc_no_prob":   btts_dc_no_prob,
        "btts_dc_analysis":  btts_dc_analysis,
        # Combo market probabilities from the DC matrix.
        "combo_analysis": combo_analysis,
    }
