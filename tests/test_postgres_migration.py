import sqlite3
from pathlib import Path

import pytest

from database import db_connection
from scripts.migrate_sqlite_to_postgres import migrate


def _create_sqlite_source(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("""
            CREATE TABLE events (
                event_id TEXT PRIMARY KEY,
                event_name TEXT NOT NULL,
                start_time TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                tournament_id TEXT NOT NULL DEFAULT '',
                tournament_name TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE findings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL,
                event_name TEXT NOT NULL,
                start_time TEXT NOT NULL,
                target_market_name TEXT NOT NULL,
                target_selection_name TEXT NOT NULL,
                target_odds REAL NOT NULL,
                cover_selections_json TEXT NOT NULL,
                o_cover REAL NOT NULL,
                edge REAL NOT NULL,
                found_at TEXT NOT NULL
            )
        """)
        conn.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
            (
                "event-1",
                "Home - Away",
                "2026-03-15T15:00:00+00:00",
                "2026-03-15T14:00:00+00:00",
                "league-1",
                "League One",
            ),
        )
        conn.execute(
            "INSERT INTO findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                41,
                "event-1",
                "Home - Away",
                "2026-03-15T15:00:00+00:00",
                "Over/Under 2.5",
                "Under 2.5",
                2.8,
                "[]",
                2.1,
                0.3,
                "2026-03-15T14:00:00+00:00",
            ),
        )


def test_migration_backs_up_source_and_imports_rows(postgres_database, tmp_path):
    source = tmp_path / "dutching.db"
    _create_sqlite_source(source)

    counts = migrate([source], postgres_database)

    assert counts == {"events": 1, "findings": 1}
    backups = list(tmp_path.glob("dutching.db.pre-postgres-*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(source) as source_conn:
        assert source_conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    with db_connection(postgres_database) as conn:
        row = conn.execute(
            "SELECT event_name, tournament_name FROM events WHERE event_id = ?",
            ("event-1",),
        ).fetchone()
        next_finding_id = conn.execute("""
            INSERT INTO findings
                (event_id, event_name, start_time, target_market_name,
                 target_selection_name, target_odds, cover_selections_json,
                 o_cover, edge, found_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING id
        """, (
            "event-2", "Another - Match", "2026-03-16", "Over/Under 2.5",
            "Over 2.5", 2.0, "[]", 1.8, 0.1, "2026-03-16",
        )).fetchone()[0]
    assert tuple(row) == ("Home - Away", "League One")
    assert next_finding_id == 42


def test_migration_refuses_nonempty_destination(postgres_database, tmp_path):
    source = tmp_path / "dutching.db"
    _create_sqlite_source(source)
    with db_connection(postgres_database) as conn:
        conn.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
            ("existing", "A - B", "2026-03-15", "2026-03-15", "", ""),
        )

    with pytest.raises(RuntimeError, match="non-empty PostgreSQL tables"):
        migrate([source], postgres_database)
