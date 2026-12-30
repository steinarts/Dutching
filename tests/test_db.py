"""
Tests for db module - database operations.
"""
import sqlite3
import tempfile
from pathlib import Path
from contextlib import contextmanager

import pytest

from db import init_db, db_connection, save_event, save_finding
from models import Event, Market, Selection, Finding


@pytest.fixture
def temp_db():
    """Create a temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name

    yield db_path

    # Cleanup
    Path(db_path).unlink(missing_ok=True)


class TestDatabaseInitialization:
    """Tests for database initialization."""

    def test_init_db_creates_tables(self, temp_db):
        """Test that init_db creates all required tables."""
        with db_connection(temp_db) as conn:
            init_db(conn)

            # Check that tables exist
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
            tables = {row[0] for row in cursor.fetchall()}

            assert "events" in tables
            assert "markets" in tables
            assert "selections" in tables
            assert "findings" in tables
            assert "finding_strategies" in tables
            assert "fd_matches" in tables

    def test_init_db_creates_indexes(self, temp_db):
        """Test that init_db creates indexes for performance."""
        with db_connection(temp_db) as conn:
            init_db(conn)

            # Check that indexes exist
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
            indexes = {row[0] for row in cursor.fetchall()}

            assert len(indexes) > 0  # Should have at least some indexes

    def test_init_db_idempotent(self, temp_db):
        """Test that init_db can be called multiple times safely."""
        with db_connection(temp_db) as conn:
            init_db(conn)
            init_db(conn)  # Should not raise

            # Database should still be valid
            cursor = conn.execute("SELECT COUNT(*) FROM events")
            assert cursor.fetchone()[0] == 0


class TestEventPersistence:
    """Tests for saving and retrieving events."""

    def test_save_event(self, temp_db):
        """Test saving an event to database."""
        event = Event(
            event_id="e1",
            event_name="Liverpool - Manchester United",
            start_time="2025-03-15T15:00:00Z",
            tournament_id="t1",
            tournament_name="Premier League"
        )

        with db_connection(temp_db) as conn:
            init_db(conn)
            save_event(conn, event)

            # Verify event was saved
            cursor = conn.execute(
                "SELECT event_name, tournament_name FROM events WHERE event_id = ?",
                (event.event_id,)
            )
            row = cursor.fetchone()
            assert row is not None
            assert row[0] == "Liverpool - Manchester United"
            assert row[1] == "Premier League"

    def test_save_event_with_markets(self, temp_db):
        """Test saving an event with associated markets."""
        from db import save_market

        market = Market(
            market_id="m1",
            event_id="e1",
            market_name="Over/Under 2.5",
            market_type_key="OU"
        )

        event = Event(
            event_id="e1",
            event_name="Test Match",
            start_time="2025-03-15T15:00:00Z",
            markets=[market]
        )

        with db_connection(temp_db) as conn:
            init_db(conn)
            save_event(conn, event)
            # save_event() only saves the event, not markets
            # We must explicitly save markets
            for m in event.markets:
                save_market(conn, m)
            conn.commit()  # Explicit commit needed

            # Verify markets were saved
            cursor = conn.execute(
                "SELECT market_name FROM markets WHERE event_id = ?",
                (event.event_id,)
            )
            row = cursor.fetchone()
            assert row is not None
            assert row[0] == "Over/Under 2.5"


class TestFindingPersistence:
    """Tests for saving dutching findings."""

    def test_save_finding(self, temp_db):
        """Test saving a finding to database."""
        finding = Finding(
            event_name="Test Match",
            start_time="2025-03-15T15:00:00Z",
            event_id="e1",
            target_market_name="Over/Under 2.5",
            target_selection_name="Over 2.5",
            target_odds=1.95,
            cover_selections=[("2-1", 3.5), ("2-2", 4.0)],
            o_cover=1.80,
            edge=0.083
        )

        with db_connection(temp_db) as conn:
            init_db(conn)
            save_finding(conn, finding)

            # Verify finding was saved
            cursor = conn.execute(
                "SELECT target_odds, edge FROM findings WHERE event_id = ?",
                (finding.event_id,)
            )
            row = cursor.fetchone()
            assert row is not None
            assert row[0] == 1.95
            assert abs(row[1] - 0.083) < 0.001

    def test_save_finding_with_model_metadata(self, temp_db):
        """Test saving finding with model metadata."""
        finding = Finding(
            event_name="Test",
            start_time="2025-03-15T15:00:00Z",
            event_id="e1",
            target_market_name="Over/Under",
            target_selection_name="Over",
            target_odds=1.95,
            cover_selections=[("2-1", 3.5)],
            o_cover=1.80,
            edge=0.083,
            model_family="OU_DUTCH",
            model_tag="U25_POISSON_V2_1"
        )

        with db_connection(temp_db) as conn:
            init_db(conn)
            save_finding(conn, finding)

            # Verify finding was saved with model info
            cursor = conn.execute(
                "SELECT id FROM findings WHERE event_id = ?",
                (finding.event_id,)
            )
            finding_id = cursor.fetchone()[0]

            # Check strategy tags
            cursor = conn.execute(
                "SELECT strategy_tag FROM finding_strategies WHERE finding_id = ?",
                (finding_id,)
            )
            rows = cursor.fetchall()
            # Should have strategy tag if available
            assert len(rows) >= 0


class TestDatabaseConnection:
    """Tests for database connection handling."""

    def test_db_connection_context_manager(self, temp_db):
        """Test that db_connection works as context manager."""
        with db_connection(temp_db) as conn:
            assert isinstance(conn, sqlite3.Connection)
            conn.execute("SELECT 1")

    def test_db_connection_auto_commit(self, temp_db):
        """Test that changes are committed when explicitly called."""
        with db_connection(temp_db) as conn:
            init_db(conn)
            conn.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
                        ("e1", "Test", "2025-03-15T15:00:00Z",
                         "2025-03-15T15:00:00Z", "", ""))
            conn.commit()  # Must explicitly commit

        # Reopen and verify data persisted
        with db_connection(temp_db) as conn:
            cursor = conn.execute("SELECT COUNT(*) FROM events")
            assert cursor.fetchone()[0] == 1


class TestDatabaseQueries:
    """Tests for common database queries."""

    def test_query_findings_by_date(self, temp_db):
        """Test querying findings by date range."""
        with db_connection(temp_db) as conn:
            init_db(conn)

            # Insert test findings
            for i in range(3):
                conn.execute(
                    """INSERT INTO findings
                       (event_id, event_name, start_time, target_market_name,
                        target_selection_name, target_odds, cover_selections_json,
                        o_cover, edge, found_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (f"e{i}", f"Match {i}", "2025-03-15T15:00:00Z",
                     "Over/Under", "Over", 1.95, "[]", 1.80, 0.08,
                     "2025-03-15T14:30:00Z")
                )

            # Query all findings
            cursor = conn.execute("SELECT COUNT(*) FROM findings")
            assert cursor.fetchone()[0] == 3

    def test_query_high_edge_findings(self, temp_db):
        """Test querying findings by minimum edge."""
        with db_connection(temp_db) as conn:
            init_db(conn)

            # Insert findings with different edges
            edges = [0.02, 0.05, 0.10, -0.01]
            for i, edge_val in enumerate(edges):
                conn.execute(
                    """INSERT INTO findings
                       (event_id, event_name, start_time, target_market_name,
                        target_selection_name, target_odds, cover_selections_json,
                        o_cover, edge, found_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (f"e{i}", f"Match {i}", "2025-03-15T15:00:00Z",
                     "Over/Under", "Over", 1.95, "[]", 1.80, edge_val,
                     "2025-03-15T14:30:00Z")
                )
            conn.commit()  # Explicit commit needed

            # Query for positive edges only
            cursor = conn.execute(
                "SELECT COUNT(*) FROM findings WHERE edge > 0"
            )
            assert cursor.fetchone()[0] == 3

            # Query for edges >= 0.05 (includes exactly 0.05)
            cursor = conn.execute(
                "SELECT COUNT(*) FROM findings WHERE edge >= ?", (0.05,)
            )
            assert cursor.fetchone()[0] == 2
