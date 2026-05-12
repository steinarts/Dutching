# Plan: Dutching Dashboard (Flask Web App)

## TL;DR
Bygge en Flask-basert webdashboard som leser direkte fra dutching.db og viser ytelse, kommende kamper og systemhelse. Auto-oppdateres via eksisterende NT task scheduler. Ingen ny database — bare nye Flask-ruter og HTML-templates.

## Teknologivalg
- **Flask** (legges til requirements.txt) — lightweight web-server
- **Chart.js** (CDN) — visualiseringer uten npm/build-step
- **Bootstrap 5** (CDN) — responsive dark-theme gratis
- **Jinja2** (medfølger Flask) — templating
- Ingen ORM, ingen React — ren Python + SQL mot eksisterende dutching.db

## Mappe/fil-struktur
```
dutching/
  dashboard/
    app.py              ← Flask-app, alle ruter
    templates/
      base.html         ← felles layout, CDN-imports, navbar
      index.html        ← hoved-dashboard (extends base)
    static/
      css/style.css     ← custom dark-theme CSS
      js/charts.js      ← Chart.js initialiseringer
```
Start-kommando: `python dashboard/app.py --db dutching.db --port 5001`

## Seksjoner å bygge (faser)

### Fase 1 – Grunnstruktur + Health
1. Flask-app med én route `/` som renderer index.html
2. API-rute `GET /api/alerts` → JSON med:
   - Antall value_bets uten nt_results (manglende resultater)
   - Antall findings uten nt_event_result_link (ulenka)
   - Antall fd_matches med status != FINISHED etter 150 min
   - Siste fetched_at fra events + fd_matches (stale data warning)
3. Alert-seksjon øverst på dashboardet med fargede badges

### Fase 2 – Performance-kort (7d / 30d / all-time)
4. API-rute `GET /api/performance?period=7d|30d|all` → JSON med:
   - Findings: N, evaluerte, Hit%, ROI, mean_edge
   - Value bets: N (CS), Hit%, ROI
   - Begge: P/L i enheter (flat 1-enhet per spill)
5. Tre kort øverst på dashboardet (Bootstrap cards)

### Fase 3 – Per-marked og per-liga tabeller
6. API-rute `GET /api/per-market` → JSON per market_type (OU, BTTS, HUB+OU, CS, 1X2)
7. API-rute `GET /api/per-league` → JSON per competition_code med snitt mål, Hit%, ROI
8. To sortable tabeller i dashboardet

### Fase 4 – Grafer
9. API-rute `GET /api/bankroll` → JSON tidsserie: [dato, flat-avkastning, kelly-avkastning]
   - Flat: start 100 enheter, 1 enhet per finding (normalisert)
   - Kelly: f = edge / (odds-1), maks 5% av bank
10. API-rute `GET /api/calibration` → JSON: edge-bøtter vs faktisk hit-rate
    - Bøtter: 2-5%, 5-10%, 10-15%, 15-20%, 20%+
    - Expected = gjennomsnittlig 1/odds per bøtte
11. Line chart: Bankroll over tid — Chart.js
12. Bar chart: Edge-kalibrering — expected vs actual — Chart.js

### Fase 5 – Kommende kamper
13. API-rute `GET /api/upcoming` → JSON for neste 48h:
    - Findings fra findings WHERE start_time > now
    - Value bets fra value_bets WHERE analysis_time nylig AND ikke i nt_results ennå
    - Poisson-fits fra poisson_fits.db (lambda_home, lambda_away, over/under probs)
14. Tabell med sortering på edge, klassifisering, odds

### Fase 6 – Oddshistorikk + CLV
15. API-rute `GET /api/odds-history/<event_id>` → JSON fra odds_history-tabellen
16. API-rute `GET /api/clv` → JSON fra value_bets_clv view (om tilgjengelig)
17. Mini line chart for odds-bevegelse, vises i en modal/popup per kamp

### Fase 7 – Cron-integrasjon
18. Legg til oppstart av dashboard.py i setup_tasks.ps1 / register_nt_task.ps1
    (eller som et eget NT-task "DutchingDashboard" på port 5001)

## Relevante filer
- `c:\projects\repos\dutching\db.py` — db_connection(), init_db() — gjenbruk direkte
- `c:\projects\repos\dutching\backtest.py` — run_backtest(), BacktestRow, BacktestSummary — gjenbruk i /api/performance og /api/per-market
- `c:\projects\repos\dutching\scripts\backtest.py` — CLI-versjon, se som referanse for run_backtest parametre
- `c:\projects\repos\dutching\requirements.txt` — legg til flask>=3.0
- `c:\projects\repos\dutching\register_nt_task.ps1` — mal for NT-task registrering
- Tabeller: findings, value_bets, nt_results, fd_matches, nt_event_result_link, odds_history, model_predictions

## Verifikasjonsteps
1. `python dashboard/app.py` starter uten feil, port 5001 svarer
2. `/api/alerts` returnerer korrekte tall (verifiser mot kjente mangler)
3. `/api/performance?period=7d` matcher output fra `scripts/backtest.py --date-from ...`
4. Grafer vises uten JS-feil i browser console
5. Upcoming-seksjonen viser riktige fremtidige kamper
6. NT-task autocron starter dashboard ved boot

## Keybeslutninger og avgrensninger
- **Ingen autentisering** — kun lokal tilgang (localhost:5001)
- **Ingen database-skriveopperasjoner** fra dashboardet — read-only
- Flask development server er OK for lokal bruk; ingen produksjonsserver nødvendig
- P/L beregnes som flat 1-enhet per finding (ikke faktiske pengeinnsatser)
- Kelly-simulering bruker f = edge/(odds-1) men caps på 5% av bank
- CLV-seksjonen kun vist om value_bets_clv view har data
