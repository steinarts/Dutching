"""
Backfill tournament_id / tournament_name for existing events by re-fetching from NT API.
Only updates rows where tournament_name is currently empty.
"""
import sys
from pathlib import Path
import logging

sys.path.insert(0, str(Path(__file__).parent.parent))

from db import db_connection

from api_client import fetch_events

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger(__name__)

def main() -> None:
    with db_connection() as db:

        # Find all unique dates that have events with empty tournament_name
        rows = db.execute("""
            SELECT DISTINCT start_time::date AS dag
            FROM events
            WHERE tournament_name = ''
            ORDER BY dag
        """).fetchall()

        dates = [r["dag"] for r in rows if r["dag"]]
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
                WHERE start_time::date = ? AND tournament_name = ''
            """, (d,)).fetchall()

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


if __name__ == "__main__":
    main()
