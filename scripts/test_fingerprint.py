import numpy as np

from odds_market_analyzer.match_fingerprint import (
    build_fingerprint,
    print_fingerprint_summary
)

from odds_market_analyzer.poisson import build_score_matrix
from odds_market_analyzer.dixon_coles import build_dc_score_matrix


# eksempeldata
event_id = "test_1"
event_name = "Famalicao - FC Arouca"

lambda_home = 1.65
lambda_away = 0.95

# bygg score-matrise
matrix_poisson = np.array(build_score_matrix(lambda_home, lambda_away, max_goals=7))

# Dixon-Coles justering
rho = -0.10
matrix_dc = np.array(build_dc_score_matrix(lambda_home, lambda_away, rho=rho, max_goals=7))


# dummy bookmaker odds-funksjon
def bookie_score_odds(event_id, home, away):
    return None   # vi hopper over bookie-odds nå


# bygg fingerprint
fp = build_fingerprint(
    event_id,
    event_name,
    lambda_home,
    lambda_away,
    matrix_poisson,
    matrix_dc,
    bookie_score_odds
)

# print resultat
print_fingerprint_summary(fp)
