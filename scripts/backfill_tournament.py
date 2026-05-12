"""
Backfill tournament_id / tournament_name for existing events by re-fetching from NT API.
Only updates rows where tournament_name is currently empty.
"""
import sqlite3
import sys
from datetime import date, timedelta, datetime
import logging

sys.path.insert(0, '.')
from api_client import fetch_events

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger(__name__)

DB_PATH = "dutching.db"

def main() -> None:
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row

    # Find all unique dates that have events with empty tournament_name
    rows = db.execute("""
        SELECT DISTINCT DATE(start_time) AS dag
        FROM events
        WHERE tournament_name = ''
        ORDER BY dag
    """).fetchall()

    dates = [date.fromisoformat(r["dag"]) for r in rows if r["dag"]]
    log.info("Dager å backfille: %d  (%s → %s)", len(dates),
             dates[0].isoformat() if dates else "-",
             dates[-1].isoformat() if dates else "-")

    updated_total = 0

    for d in dates:
        try:
            events = fetch_events(d)
        except Exception as exc:
            log.warning("Feil ved henting %s: %s", d.isoformat(), exc)
            continue

        # Build lookup by event_id
        lookup = {e.event_id: e for e in events}

        # Find events in DB for this date with empty tournament_name
        db_rows = db.execute("""
            SELECT event_id FROM events
            WHERE DATE(start_time) = ? AND tournament_name = ''
        """, (d.isoformat(),)).fetchall()

        updated = 0
        for row in db_rows:
            ev = lookup.get(row["event_id"])
            if ev and ev.tournament_name:
                db.execute("""
                    UPDATE events
                    SET tournament_id = ?, tournament_name = ?
                    WHERE event_id = ?
                """, (ev.tournament_id, ev.tournament_name, ev.event_id))
                updated += 1

        db.commit()
        log.info("%s: %d/%d events oppdatert", d.isoformat(), updated, len(db_rows))
        updated_total += updated

    log.info("Ferdig. Totalt oppdatert: %d events", updated_total)
    db.close()


if __name__ == "__main__":
    main()
