"""
Manuelt registrer kampresultat for events som ikke er koblet via fd_matches.

Slår opp event_id basert på deler av event_name og dato, viser treff,
og lagrer resultatet i nt_results-tabellen.

Usage:
    python add_result.py
    python add_result.py --event "Barnet" --date 2026-03-14 --home 1 --away 2
    python add_result.py --list --date 2026-03-14
"""
import argparse
import sqlite3
from datetime import datetime, timezone


DB_PATH = "dutching.db"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def search_events(conn: sqlite3.Connection, name: str, date: str) -> list[dict]:
    rows = conn.execute("""
        SELECT e.event_id, e.event_name, e.start_time,
               nr.home_goals, nr.away_goals,
               l.fd_match_id
        FROM events e
        LEFT JOIN nt_results nr ON nr.event_id = e.event_id
        LEFT JOIN nt_event_result_link l ON l.nt_event_id = e.event_id
        WHERE e.event_name LIKE ?
          AND e.start_time LIKE ?
        ORDER BY e.start_time
    """, (f"%{name}%", f"{date}%")).fetchall()
    return [
        {
            "event_id":   r[0],
            "event_name": r[1],
            "start_time": r[2],
            "nt_result":  f"{r[3]}-{r[4]}" if r[3] is not None else None,
            "fd_linked":  r[5] is not None,
        }
        for r in rows
    ]


def list_unresolved(conn: sqlite3.Connection, date: str | None) -> list[dict]:
    where = "WHERE nr.event_id IS NULL AND l.fd_match_id IS NULL"
    params: list = []
    if date:
        where += " AND e.start_time LIKE ?"
        params.append(f"{date}%")
    rows = conn.execute(f"""
        SELECT e.event_id, e.event_name, e.start_time
        FROM events e
        LEFT JOIN nt_results nr ON nr.event_id = e.event_id
        LEFT JOIN nt_event_result_link l ON l.nt_event_id = e.event_id
        {where}
        ORDER BY e.start_time DESC
        LIMIT 50
    """, params).fetchall()
    return [{"event_id": r[0], "event_name": r[1], "start_time": r[2]} for r in rows]


def save_result(conn: sqlite3.Connection, event_id: str, home: int, away: int) -> None:
    conn.execute("""
        INSERT INTO nt_results (event_id, home_goals, away_goals, raw_status, fetched_at)
        VALUES (?, ?, ?, 'manual', ?)
        ON CONFLICT(event_id) DO UPDATE SET
            home_goals = excluded.home_goals,
            away_goals = excluded.away_goals,
            raw_status = 'manual',
            fetched_at = excluded.fetched_at
    """, (event_id, home, away, _now_iso()))
    conn.commit()


def interactive_mode(conn: sqlite3.Connection) -> None:
    print("\n  Manuell resultatregistrering")
    print("  ─────────────────────────────")
    name  = input("  Søk etter kamp (del av navn): ").strip()
    date  = input("  Dato (YYYY-MM-DD, blank=alle): ").strip() or ""

    events = search_events(conn, name, date)
    if not events:
        print("  Ingen kamper funnet.")
        return

    print(f"\n  Treff:")
    for i, e in enumerate(events):
        status = f"Resultat: {e['nt_result']}" if e["nt_result"] else ("fd-koblet" if e["fd_linked"] else "IKKE koblet")
        print(f"  [{i}] {e['event_name']:<45} {e['start_time'][:10]}  {status}")

    idx_str = input("\n  Velg nummer: ").strip()
    if not idx_str.isdigit() or int(idx_str) >= len(events):
        print("  Ugyldig valg.")
        return

    chosen = events[int(idx_str)]
    print(f"\n  {chosen['event_name']}")
    home_str = input("  Hjemmemål: ").strip()
    away_str = input("  Bortemål : ").strip()

    if not home_str.isdigit() or not away_str.isdigit():
        print("  Ugyldig antall mål.")
        return

    save_result(conn, chosen["event_id"], int(home_str), int(away_str))
    print(f"  ✓ Lagret: {chosen['event_name']} → {home_str}-{away_str}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Manuell resultatregistrering")
    parser.add_argument("--db",    default=DB_PATH)
    parser.add_argument("--event", metavar="NAVN",  help="Søkestreng for kamp")
    parser.add_argument("--date",  metavar="DATO",  help="Kampdato YYYY-MM-DD")
    parser.add_argument("--home",  type=int,        help="Hjemmemål")
    parser.add_argument("--away",  type=int,        help="Bortemål")
    parser.add_argument("--list",  action="store_true", help="List ukoblede kamper")
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row

    if args.list:
        rows = list_unresolved(conn, args.date)
        print(f"\n  Ukoblede kamper (maks 50):")
        for r in rows:
            print(f"  {r['event_id']:<20} {r['event_name']:<45} {r['start_time'][:10]}")
        print()
        conn.close()
        return

    if args.event and args.date and args.home is not None and args.away is not None:
        # Non-interactive mode
        events = search_events(conn, args.event, args.date)
        if not events:
            print(f"Ingen kamp funnet for '{args.event}' på {args.date}.")
            conn.close()
            return
        if len(events) > 1:
            print(f"Flere treff — spesifiser mer:")
            for e in events:
                print(f"  {e['event_id']}  {e['event_name']}  {e['start_time'][:10]}")
            conn.close()
            return
        chosen = events[0]
        save_result(conn, chosen["event_id"], args.home, args.away)
        print(f"Lagret: {chosen['event_name']} → {args.home}-{args.away}")
    else:
        interactive_mode(conn)

    conn.close()


if __name__ == "__main__":
    main()
