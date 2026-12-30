# odds_market_analyzer/match_fingerprint.py
from __future__ import annotations
import json
import math
from typing import List, Tuple, Dict, Any
import numpy as np
from datetime import datetime
import psycopg
try:
    from matplotlib import pyplot as plt
except ImportError:
    plt = None


# Forutsetning: du har funksjoner:
# - build_score_matrix(lambda_home, lambda_away, max_goals=7) -> np.ndarray
# - apply_dixon_coles(matrix, lambda_home, lambda_away, rho) -> np.ndarray
# - fair_odds_from_prob(p) -> float (1/p)
# - get_bookie_odds_for_score(event_id, i, j) -> Optional[float]  # fra nt_selections/markets

def fair_odds(prob: float) -> float:
    return float('inf') if prob <= 0 else 1.0 / prob

def top_n_scores(matrix: np.ndarray, n: int = 10) -> List[Dict[str, Any]]:
    matrix = np.asarray(matrix)
    rows, cols = matrix.shape
    flat = []
    for i in range(rows):
        for j in range(cols):
            flat.append(((i, j), float(matrix[i, j])))
    flat.sort(key=lambda x: x[1], reverse=True)
    result = []
    for (i, j), p in flat[:n]:
        result.append({"score": f"{i}-{j}", "home": i, "away": j, "prob": p})
    return result

def marginal_probs(matrix: np.ndarray) -> Dict[str, float]:
    matrix = np.asarray(matrix)
    rows, cols = matrix.shape
    home_probs = [sum(matrix[i, :]) for i in range(rows)]
    away_probs = [sum(matrix[:, j]) for j in range(cols)]
    res = {
        "home_scores_0": float(home_probs[0] if len(home_probs) > 0 else 0.0),
        "home_scores_2plus": float(sum(home_probs[2:])) if len(home_probs) > 2 else 0.0,
        "home_scores_3plus": float(sum(home_probs[3:])) if len(home_probs) > 3 else 0.0,
        "away_scores_0": float(away_probs[0] if len(away_probs) > 0 else 0.0),
        "away_scores_2plus": float(sum(away_probs[2:])) if len(away_probs) > 2 else 0.0,
        "away_scores_3plus": float(sum(away_probs[3:])) if len(away_probs) > 3 else 0.0,
    }
    return res

def save_heatmap_png(matrix: np.ndarray, path: str, title: str = "") -> None:
    matrix = np.asarray(matrix)
    if plt is None:
        return

    fig, ax = plt.subplots(figsize=(6,5))
    im = ax.imshow(matrix, origin="lower", aspect="auto")
    ax.set_xlabel("Away goals")
    ax.set_ylabel("Home goals")
    ax.set_title(title)
    plt.colorbar(im, ax=ax)
    # annotate top cells
    rows, cols = matrix.shape
    for i in range(rows):
        for j in range(cols):
            v = matrix[i, j]
            if v > 0.01:  # annotate only somewhat likely scores
                ax.text(j, i, f"{v*100:.1f}%", ha="center", va="center", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)

def match_entropy(matrix: np.ndarray) -> float:
    """Shannon entropy of the score probability matrix.

    Higher values = more unpredictable match.
    Only non-zero cells contribute (0 * log(0) is defined as 0 in information theory).
    """
    matrix = np.asarray(matrix)
    flat = matrix.flatten()
    flat = flat[flat > 0]
    return float(-np.sum(flat * np.log(flat)))


def build_fingerprint(event_id: str,
                      event_name: str,
                      lambda_home: float,
                      lambda_away: float,
                      matrix_poisson: np.ndarray,
                      matrix_dc: np.ndarray | None,
                      bookie_score_odds_callable,  # function(event_id, i, j) -> odds or None
                      max_goals: int = 7,
                      min_cs_prob: float = 0.04,
                      max_fair_odds: float = 25.0,
                      max_bookie_odds: float = 50.0) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat() + "Z"
    lambda_total = lambda_home + lambda_away

    # DC preferred if available — convert once to numpy for all derived metrics.
    model_matrix = matrix_dc if matrix_dc is not None else matrix_poisson
    m = np.asarray(model_matrix)
    rows, cols = m.shape

    # ── entropy ───────────────────────────────────────────────────────────────
    entropy = match_entropy(m)

    # ── outcome probabilities ─────────────────────────────────────────────────
    home_win_prob = float(np.sum([m[i, j] for i in range(rows) for j in range(cols) if i > j]))
    draw_prob     = float(np.sum([m[i, j] for i in range(rows) for j in range(cols) if i == j]))
    away_win_prob = float(np.sum([m[i, j] for i in range(rows) for j in range(cols) if j > i]))
    dominance_index = home_win_prob - away_win_prob

    # ── goal volatility (std dev of total-goals distribution) ─────────────────
    max_total = rows + cols - 2
    total_dist = np.zeros(max_total + 1)
    for i in range(rows):
        for j in range(cols):
            total_dist[i + j] += m[i, j]
    goals = np.arange(max_total + 1, dtype=float)
    mean_goals = float(np.sum(goals * total_dist))
    goal_volatility = float(np.sqrt(np.sum(total_dist * (goals - mean_goals) ** 2)))

    # ── profile classification ────────────────────────────────────────────────
    if dominance_index > 0.35:
        profile = "clear_home_fav"
    elif dominance_index < -0.35:
        profile = "clear_away_fav"
    elif abs(dominance_index) < 0.12 and entropy > 2.5:
        profile = "chaotic_balanced"
    elif abs(dominance_index) < 0.12:
        profile = "balanced"
    elif dominance_index > 0:
        profile = "lean_home"
    else:
        profile = "lean_away"

    # ── tempo ─────────────────────────────────────────────────────────────────
    if lambda_total < 2.2:
        tempo_class = "defensive"
    elif lambda_total < 2.8:
        tempo_class = "balanced"
    else:
        tempo_class = "high_scoring"

    # ── top scores + bookie annotation ───────────────────────────────────────
    top_scores = top_n_scores(m, 30)
    cs_entries = []
    cs_filtered = []
    for entry in top_scores:
        i = entry["home"]
        j = entry["away"]
        p = entry["prob"]
        fair = fair_odds(p) if p > 0 else None
        bookie = bookie_score_odds_callable(event_id, i, j)
        edge = None
        ev = None
        if fair is not None and bookie is not None:
            edge = bookie / fair - 1.0
            ev = p * bookie - 1.0
        cs_entries.append({
            "score": entry["score"],
            "prob": p,
            "fair_odds": fair,
            "bookie_odds": bookie,
            "edge": edge,
            "ev": ev
        })
        if (p >= min_cs_prob) and (fair is not None and fair <= max_fair_odds) and (bookie is not None and bookie <= max_bookie_odds):
            cs_filtered.append(cs_entries[-1])

    # marginal probs
    marg = marginal_probs(m)

    # ── BTTS from the DC-preferred matrix ─────────────────────────────────────
    # Both-teams-to-score = sum of all cells where home >= 1 AND away >= 1.
    btts_yes_prob = float(np.sum(m[1:, 1:]))
    btts_no_prob  = 1.0 - btts_yes_prob

    # find top EV in filtered list
    best_ev = None
    if cs_filtered:
        best_ev = sorted(cs_filtered, key=lambda x: (x["ev"] or -999), reverse=True)[0]

    return {
        "event_id": event_id,
        "event_name": event_name,
        "fetched_at": now,
        "lambda_home": lambda_home,
        "lambda_away": lambda_away,
        "lambda_total": lambda_total,
        "tempo": tempo_class,
        "entropy": entropy,
        "home_win_prob": home_win_prob,
        "draw_prob": draw_prob,
        "away_win_prob": away_win_prob,
        "dominance_index": dominance_index,
        "goal_volatility": goal_volatility,
        "profile": profile,
        "marginal_probs": marg,
        "top_scores_raw": cs_entries,
        "top_scores_filtered": cs_filtered,
        "best_cs_ev": best_ev,
        # BTTS from DC-preferred matrix
        "btts_yes_prob": btts_yes_prob,
        "btts_no_prob":  btts_no_prob,
    }

# Example CLI helper
def print_fingerprint_summary(fp: Dict[str, Any]) -> None:
    print(f"\nMatch: {fp['event_name']}")
    print(f"  market_implied_goals  home={fp['lambda_home']:.2f}  away={fp['lambda_away']:.2f}  total={fp['lambda_total']:.2f}")
    print(f"  tempo: {fp['tempo']}")
    print(f"  entropy: {fp['entropy']:.3f}")
    print(f"  profile: {fp['profile']}")
    print()
    print("  Outcome probabilities")
    print(f"  {'Home win':<10} {fp['home_win_prob'] * 100:>5.1f}%")
    print(f"  {'Draw':<10} {fp['draw_prob'] * 100:>5.1f}%")
    print(f"  {'Away win':<10} {fp['away_win_prob'] * 100:>5.1f}%")
    print()
    print(f"  dominance_index: {fp['dominance_index']:+.3f}")
    print(f"  goal_volatility: {fp['goal_volatility']:.3f}")
    print()
    print("  Marginal goal probs")
    print("                         Home    Away")
    print("  Scores 0              {:5.1%}   {:5.1%}".format(
        fp['marginal_probs']['home_scores_0'], fp['marginal_probs']['away_scores_0']))
    print("  Scores 2+             {:5.1%}   {:5.1%}".format(
        fp['marginal_probs']['home_scores_2plus'], fp['marginal_probs']['away_scores_2plus']))
    print()
    print("  Top model scores")
    for e in fp['top_scores_raw'][:5]:
        print(f"    {e['score']:>3}  {e['prob']*100:4.1f}%")
    # BTTS summary (from DC matrix; always available)
    print()
    print("  BTTS (DC matrix)")
    print(f"  {'Yes':<10} {fp['btts_yes_prob'] * 100:>5.1f}%  "
          f"(fair {1.0/fp['btts_yes_prob']:.2f})")
    print(f"  {'No':<10} {fp['btts_no_prob'] * 100:>5.1f}%  "
          f"(fair {1.0/fp['btts_no_prob']:.2f})")

# DB save helpers (simple)
def save_fingerprint_to_db(conn: psycopg.Connection, fp: Dict[str, Any], heatmap_png_path: str | None = None):
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS match_fingerprint (
        event_id TEXT PRIMARY KEY,
        fetched_at TEXT,
        lambda_home REAL,
        lambda_away REAL,
        lambda_total REAL,
        loss_poisson REAL,
        loss_dc REAL,
        top_scores_json TEXT,
        fingerprint_json TEXT,
        heatmap_path TEXT
    )
    """)
    cur.execute("""
    INSERT INTO match_fingerprint (
        event_id, fetched_at, lambda_home, lambda_away, lambda_total,
        loss_poisson, loss_dc, top_scores_json, fingerprint_json, heatmap_path
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT (event_id) DO UPDATE SET
        fetched_at = EXCLUDED.fetched_at,
        lambda_home = EXCLUDED.lambda_home,
        lambda_away = EXCLUDED.lambda_away,
        lambda_total = EXCLUDED.lambda_total,
        loss_poisson = EXCLUDED.loss_poisson,
        loss_dc = EXCLUDED.loss_dc,
        top_scores_json = EXCLUDED.top_scores_json,
        fingerprint_json = EXCLUDED.fingerprint_json,
        heatmap_path = EXCLUDED.heatmap_path
    """, (
        fp["event_id"],
        fp["fetched_at"],
        fp["lambda_home"],
        fp["lambda_away"],
        fp["lambda_total"],
        fp.get("loss_poisson"),
        fp.get("loss_dc"),
        json.dumps(fp["top_scores_raw"]),
        json.dumps(fp),
        heatmap_png_path
    ))
    conn.commit()

