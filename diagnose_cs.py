"""
CS Diagnostic tool for dutching findings.

Bruker run_backtest() for korrekt win-inferens, deretter analyserer
edge-kalibrering, odds-fordeling og score-familier.

Usage:
    python diagnose_cs.py
    python diagnose_cs.py --period 30d
"""
import argparse
import json
import sys
from collections import defaultdict

import psycopg

from db import db_connection
from backtest import run_backtest, BacktestRow


# ── Helpers ───────────────────────────────────────────────────────────────────

def _edge_bucket(edge: float) -> str:
    e = edge * 100
    if e < 5:   return "1: 0–5%"
    if e < 10:  return "2: 5–10%"
    if e < 20:  return "3: 10–20%"
    if e < 40:  return "4: 20–40%"
    return               "5: 40%+"


def _odds_bucket(odds: float) -> str:
    if odds < 6:    return "1: 1–5.99"
    if odds < 10:   return "2: 6–9.99"
    if odds < 15:   return "3: 10–14.99"
    if odds < 25:   return "4: 15–24.99"
    return                 "5: 25+"


def _score_family(sel_name: str) -> str:
    """Classify a cover selection name into a score family."""
    import re
    m = re.search(r"(\d+)\s*[-–]\s*(\d+)", sel_name)
    if not m:
        return "ukjent"
    h, a = int(m.group(1)), int(m.group(2))
    mx = max(h, a)
    if mx <= 1:
        return f"1: 0-0 / 1-0 / 0-1 / 1-1"
    if mx == 2:
        return f"2: 2-0 / 0-2 / 2-1 / 1-2 / 2-2"
    if h >= 3 or a >= 3:
        return f"3: ett lag 3+"
    return f"4: annet"


def _stats(rows: list) -> dict:
    n = len(rows)
    wins = sum(1 for r in rows if r["won"])
    pl = sum(r["pl"] for r in rows)
    avg_odds = sum(r["odds"] for r in rows) / n if n else 0
    avg_edge = sum(r["edge"] for r in rows) / n if n else 0
    return {
        "n": n,
        "wins": wins,
        "hit_rate": wins / n if n else 0,
        "pl": pl,
        "roi": pl / n if n else 0,
        "avg_odds": avg_odds,
        "avg_edge": avg_edge,
    }


def _print_table(title: str, data: dict[str, list]) -> None:
    print(f"\n{'═'*90}")
    print(f"  {title}")
    print(f"{'═'*90}")
    hdr = f"  {'Gruppe':<32} {'N':>6} {'Wins':>6} {'Hit%':>7} {'P/L':>8} {'ROI':>8} {'Avg odds':>9} {'Avg edge':>9}"
    print(hdr)
    print(f"  {'-'*86}")
    for key in sorted(data):
        s = _stats(data[key])
        print(
            f"  {key:<32} {s['n']:>6} {s['wins']:>6} "
            f"{s['hit_rate']*100:>6.1f}% {s['pl']:>8.2f} "
            f"{s['roi']*100:>7.1f}% {s['avg_odds']:>9.2f} {s['avg_edge']*100:>8.1f}%"
        )


# ── Analysis 1 – ROI per edge-bøtte ──────────────────────────────────────────

def analyse_edge_buckets(rows: list[dict]) -> None:
    buckets: dict[str, list] = defaultdict(list)
    for r in rows:
        buckets[_edge_bucket(r["edge"])].append(r)
    _print_table("1) ROI per edge-bøtte  (Høyere edge → bedre ROI?)", buckets)
    print()
    print("  Tolkning: Dersom edge IKKE korrelerer med ROI er kalibreringsmodellen feil.")


# ── Analysis 2 – ROI per odds-bøtte ──────────────────────────────────────────

def analyse_odds_buckets(rows: list[dict]) -> None:
    buckets: dict[str, list] = defaultdict(list)
    for r in rows:
        buckets[_odds_bucket(r["odds"])].append(r)
    _print_table("2) ROI per odds-bøtte  (Longshots vs lavere odds?)", buckets)
    print()
    print("  Tolkning: Dersom høye odds dominerer tapene er CS-markedet 'longshot bias'-rammet.")


# ── Analysis 3 – ROI per score-familie ───────────────────────────────────────

def analyse_score_families(rows: list[dict]) -> None:
    """
    For CS duplicate findings ser vi på hvilke cover-scores som var inkludert.
    For value_bets (direkte CS) bruker vi selection_name.
    """
    buckets: dict[str, list] = defaultdict(list)
    for r in rows:
        # For value_bets CS: selection_name er scoren direkte
        if r.get("is_vb_cs"):
            fam = _score_family(r["selection_name"])
            buckets[fam].append(r)
        else:
            # For dutching findings: vis per cover_selection
            for sel_name in r.get("cover_names", []):
                fam = _score_family(sel_name)
                buckets[fam].append(r)

    _print_table("3) ROI per score-familie  (Hvilke scores overvurderes?)", buckets)
    print()
    print("  NB: For dutching teller samme finding én gang per cover-score.")


# ── Analysis 4 – Rå vs normalisert edge ──────────────────────────────────────

def analyse_edge_normalisation(conn: psycopg.Connection, date_from: str | None) -> None:
    """
    Beregner normalisert edge der CS-markedets overround fjernes først.

    edge_raw  = target_odds / o_cover - 1
    edge_norm = target_odds / o_cover_norm - 1
    der o_cover_norm bruker normaliserte CS-sannsynligheter (delt på bookmaker margin).
    """
    print(f"\n{'═'*90}")
    print("  4) Overround-analyse: Rå edge vs normalisert edge")
    print(f"{'═'*90}")

    where = ""
    params: list = []
    if date_from:
        where = "WHERE f.start_time >= ?"
        params.append(date_from)

    rows = conn.execute(f"""
        SELECT
            f.id,
            f.target_odds,
            f.o_cover,
            f.edge,
            f.cover_selections_json,
            s.impliedsum
        FROM findings f
        JOIN (
            -- Beregn sum av implisitte sannsynligheter for hele CS-markedet per event
            SELECT s2.market_id, SUM(1.0 / NULLIF(s2.odds, 0)) AS impliedsum
            FROM selections s2
            JOIN markets m ON m.market_id = s2.market_id
            WHERE m.market_type_key = 'CS'
              AND s2.odds > 1.0
            GROUP BY s2.market_id
        ) s ON s.market_id IN (
            SELECT m2.market_id FROM markets m2
            WHERE m2.event_id = f.event_id AND m2.market_type_key = 'CS'
            LIMIT 1
        )
        {where}
        LIMIT 2000
    """, params).fetchall()

    if not rows:
        print("  (Ingen data funnet – CS-seleksjoner er ikke lagret for disse funnene)")
        return

    margins = [r[5] for r in rows if r[5] and r[5] > 0]
    if not margins:
        print("  (Klarte ikke beregne overround)")
        return

    avg_margin = sum(margins) / len(margins)
    overround_pct = (avg_margin - 1.0) * 100

    # Normalisert edge: CS-sannsynligheter skaleres ned med overround
    normalised_edges = []
    for _, target_odds, o_cover, edge_raw, _, impl_sum in rows:
        if not impl_sum or not o_cover or impl_sum <= 0:
            continue
        overround = impl_sum  # f.eks. 1.25 betyr 25% margin
        # Normalisert cover-odds: CS-priser justert for margin
        o_cover_norm = o_cover / overround
        edge_norm = target_odds / o_cover_norm - 1
        normalised_edges.append((edge_raw, edge_norm))

    if normalised_edges:
        avg_raw  = sum(e[0] for e in normalised_edges) / len(normalised_edges)
        avg_norm = sum(e[1] for e in normalised_edges) / len(normalised_edges)
        print(f"  Gjennomsnittlig CS overround   : {overround_pct:.1f}%")
        print(f"  Gjennomsnittlig rå edge        : {avg_raw*100:.1f}%")
        print(f"  Gjennomsnittlig normalisert edge: {avg_norm*100:.1f}%")
        print()
        print("  Tolkning: Dersom norm_edge << raw_edge er deler av 'edge' bare overround,")
        print("            ikke en ekte prisingsfeil.")


# ── Datahenting ───────────────────────────────────────────────────────────────

def _load_finding_rows(conn: psycopg.Connection, date_from: str | None) -> list[dict]:
    """Kjør backtest og konverter til dicts med won/pl."""
    bt_rows, _ = run_backtest(conn, date_from=date_from)

    result = []
    for r in bt_rows:
        if r.won is None:
            continue
        pl = r.target_odds - 1.0 if r.won else -1.0

        # Hent cover_selections_json for score-famile-analyse
        row_db = conn.execute(
            "SELECT cover_selections_json FROM findings WHERE id = ?", (r.finding_id,)
        ).fetchone()
        cover_names: list[str] = []
        if row_db and row_db[0]:
            try:
                sels = json.loads(row_db[0])
                cover_names = [s[0] if isinstance(s, list) else str(s) for s in sels]
            except Exception:
                pass

        result.append({
            "id": r.finding_id,
            "market": r.target_market_name,
            "selection_name": r.target_selection_name,
            "odds": r.target_odds,
            "edge": r.edge,
            "won": r.won,
            "pl": pl,
            "cover_names": cover_names,
            "is_vb_cs": False,
        })
    return result


def _load_vb_cs_rows(conn: psycopg.Connection, date_from: str | None) -> list[dict]:
    """Hent CS value_bets med resultater."""
    where = "WHERE vbr.market_type = 'CS' AND vbr.won IS NOT NULL"
    params: list = []
    if date_from:
        where += " AND vbr.start_time >= ?"
        params.append(date_from)

    rows = conn.execute(f"""
        SELECT vbr.selection_name, vbr.model_pick_odds AS odds,
               vbr.edge, vbr.won, vbr.profit
        FROM value_bets_results vbr
        {where}
    """, params).fetchall()

    return [
        {
            "selection_name": r[0],
            "odds": r[1] or 0.0,
            "edge": r[2] or 0.0,
            "won": bool(r[3]),
            "pl": r[4] if r[4] is not None else (-1.0 if not r[3] else r[1] - 1.0),
            "cover_names": [],
            "is_vb_cs": True,
        }
        for r in rows
    ]


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="CS Diagnostic")
    parser.add_argument("--db", help="PostgreSQL connection URL (default: DATABASE_URL)")
    parser.add_argument("--period", choices=["7d","30d","90d","all"], default="all")
    args = parser.parse_args()

    from datetime import date, timedelta
    today = date.today()
    date_from: str | None = None
    if args.period == "7d":
        date_from = str(today - timedelta(days=7))
    elif args.period == "30d":
        date_from = str(today - timedelta(days=30))
    elif args.period == "90d":
        date_from = str(today - timedelta(days=90))

    with db_connection(args.db) as conn:
        print(f"\nDiagnostikk for: {args.db}  |  Periode: {args.period}")

        # ── Dutching findings ──────────────────────────────────────────────
        finding_rows = _load_finding_rows(conn, date_from)
        n_findings = len(finding_rows)
        print(f"\n  Dutching findings med resultat : {n_findings}")

        if n_findings > 0:
            all_stats = _stats(finding_rows)
            print(f"  Totalt  →  hits {all_stats['wins']}/{all_stats['n']}  "
                  f"({all_stats['hit_rate']*100:.1f}%)  "
                  f"P/L {all_stats['pl']:.2f}  ROI {all_stats['roi']*100:.1f}%")

            analyse_edge_buckets(finding_rows)
            analyse_odds_buckets(finding_rows)
            analyse_score_families(finding_rows)
            analyse_edge_normalisation(conn, date_from)

        # ── CS value_bets ──────────────────────────────────────────────────
        vb_rows = _load_vb_cs_rows(conn, date_from)
        n_vb = len(vb_rows)
        print(f"\n\n  CS value_bets med resultat     : {n_vb}")

        if n_vb > 0:
            vb_stats = _stats(vb_rows)
            print(f"  Totalt  →  hits {vb_stats['wins']}/{vb_stats['n']}  "
                  f"({vb_stats['hit_rate']*100:.1f}%)  "
                  f"P/L {vb_stats['pl']:.2f}  ROI {vb_stats['roi']*100:.1f}%")

            analyse_edge_buckets(vb_rows)
            analyse_odds_buckets(vb_rows)
            analyse_score_families(vb_rows)

        print(f"\n{'═'*90}\n")


if __name__ == "__main__":
    main()
