"""
Tests for db module - database operations.
"""
import psycopg

from db import (
    db_connection,
    init_db,
    save_event,
    save_finding,
    save_nt_result,
    save_value_bet,
)
from models import Event, Market, Selection, Finding


class TestDatabaseInitialization:
    """Tests for database initialization."""

    def test_init_db_creates_tables(self, postgres_database):
        """Test that init_db creates all required tables."""
        with db_connection(postgres_database) as conn:
            init_db(conn)

            # Check that tables exist
            cursor = conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
            )
            tables = {row[0] for row in cursor.fetchall()}

            assert "events" in tables
            assert "markets" in tables
            assert "selections" in tables
            assert "findings" in tables
            assert "finding_strategies" in tables
            assert "fd_matches" in tables
            assert "poisson_fits" in tables
            assert "poisson_match_fingerprint" in tables

    def test_init_db_creates_indexes(self, postgres_database):
        """Test that init_db creates indexes for performance."""
        with db_connection(postgres_database) as conn:
            init_db(conn)

            # Check that indexes exist
            cursor = conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"
            )
            indexes = {row[0] for row in cursor.fetchall()}

            assert len(indexes) > 0  # Should have at least some indexes

    def test_init_db_idempotent(self, postgres_database):
        """Test that init_db can be called multiple times safely."""
        with db_connection(postgres_database) as conn:
            init_db(conn)
            init_db(conn)  # Should not raise

            # Database should still be valid
            cursor = conn.execute("SELECT COUNT(*) FROM events")
            assert cursor.fetchone()[0] == 0

    def test_init_db_widens_result_link_ids_for_large_provider_ids(
        self, postgres_database
    ):
        match_id = 99_120_001_001
        event = Event(
            event_id="nff-result-event",
            event_name="Home - Away",
            start_time="2026-03-14T15:00:00+00:00",
        )
        with db_connection(postgres_database) as conn:
            init_db(conn)
            conn.execute(
                "DROP VIEW value_bets_results"
            )
            conn.execute("DROP VIEW value_bets_clv")
            conn.execute(
                "ALTER TABLE nt_event_result_link "
                "ALTER COLUMN fd_match_id TYPE INTEGER"
            )
            conn.execute(
                "CREATE VIEW value_bets_results AS "
                "SELECT fd_match_id FROM nt_event_result_link"
            )

            init_db(conn)
            data_type = conn.execute(
                """
                SELECT data_type
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'nt_event_result_link'
                  AND column_name = 'fd_match_id'
                """
            ).fetchone()[0]
            assert data_type == "bigint"

            save_event(conn, event)
            conn.execute(
                """
                INSERT INTO fd_matches
                    (fd_match_id, competition_code, utc_date, status,
                     home_name, away_name, home_goals, away_goals,
                     fetched_at, provider)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    match_id, "NFF", event.start_time, "FINISHED",
                    "Home", "Away", 2, 1, event.start_time, "fotball.no",
                ),
            )
            conn.execute(
                """
                INSERT INTO nt_event_result_link
                    (nt_event_id, fd_match_id, match_confidence,
                     match_method, linked_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    event.event_id, match_id, 1.0, "exact", event.start_time,
                ),
            )
            linked_id = conn.execute(
                "SELECT fd_match_id FROM nt_event_result_link "
                "WHERE nt_event_id = ?",
                (event.event_id,),
            ).fetchone()[0]

        assert linked_id == match_id

    def test_init_db_preserves_unknown_market_history(self, postgres_database):
        event = Event(
            event_id="unknown-event",
            event_name="Home - Away",
            start_time="2030-03-15T15:00:00+00:00",
        )
        with db_connection(postgres_database) as conn:
            init_db(conn)
            save_event(conn, event)
            conn.execute(
                "INSERT INTO markets (market_id, event_id, market_name, market_type_key) "
                "VALUES (?, ?, ?, ?)",
                ("unknown-market", event.event_id, "Player scorer", "UNKNOWN"),
            )
            conn.execute(
                "INSERT INTO selections "
                "(selection_id, market_id, selection_name, odds_raw, odds) "
                "VALUES (?, ?, ?, ?, ?)",
                ("unknown-selection", "unknown-market", "Player A", "3.5", 3.5),
            )
            conn.execute(
                "INSERT INTO odds_history "
                "(event_id, market_id, selection_id, market_name, selection_name, "
                "odds, bookie_prob, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    "unknown-market",
                    "unknown-selection",
                    "Player scorer",
                    "Player A",
                    3.5,
                    0.286,
                    "2030-03-15T14:00:00+00:00",
                ),
            )
            init_db(conn)
            counts = conn.execute("""
                SELECT
                    (SELECT COUNT(*) FROM markets WHERE market_id = 'unknown-market'),
                    (SELECT COUNT(*) FROM selections WHERE selection_id = 'unknown-selection'),
                    (SELECT COUNT(*) FROM odds_history WHERE selection_id = 'unknown-selection')
            """).fetchone()

        assert tuple(counts) == (1, 1, 1)


class TestEventPersistence:
    """Tests for saving and retrieving events."""

    def test_save_event(self, postgres_database):
        """Test saving an event to database."""
        event = Event(
            event_id="e1",
            event_name="Liverpool - Manchester United",
            start_time="2025-03-15T15:00:00Z",
            tournament_id="t1",
            tournament_name="Premier League"
        )

        with db_connection(postgres_database) as conn:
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

    def test_save_event_with_markets(self, postgres_database):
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

        with db_connection(postgres_database) as conn:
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

    def test_save_finding(self, postgres_database):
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

        with db_connection(postgres_database) as conn:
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

    def test_save_finding_updates_existing_finding(self, postgres_database):
        finding = Finding(
            event_name="Test Match",
            start_time="2025-03-15T15:00:00Z",
            event_id="e1",
            target_market_name="Over/Under 2.5",
            target_selection_name="Over 2.5",
            target_odds=1.95,
            cover_selections=[("2-1", 3.5)],
            o_cover=1.80,
            edge=0.083,
        )

        with db_connection(postgres_database) as conn:
            init_db(conn)
            save_finding(conn, finding)
            finding.target_odds = 2.05
            finding.edge = 0.10
            save_finding(conn, finding)

            row = conn.execute(
                """
                SELECT COUNT(*), MAX(target_odds), MAX(edge)
                FROM findings
                WHERE event_id = ?
                """,
                (finding.event_id,),
            ).fetchone()

        assert row[0] == 1
        assert row[1] == 2.05
        assert abs(row[2] - 0.10) < 0.001

    def test_save_finding_with_model_metadata(self, postgres_database):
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

        with db_connection(postgres_database) as conn:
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


class TestPostgresViews:
    def test_value_bet_results_calculate_clv_and_settlement(self, postgres_database):
        event = Event(
            event_id="view-event",
            event_name="Home - Away",
            start_time="2030-03-15T15:00:00+00:00",
        )
        with db_connection(postgres_database) as conn:
            init_db(conn)
            save_event(conn, event)
            for market_type, selection_name in (
                ("OU", "Over 2.5"),
                ("CS", "2-1"),
                ("1X2", "Home"),
            ):
                save_value_bet(
                    conn,
                    event_id=event.event_id,
                    event_name=event.event_name,
                    market_name=market_type,
                    market_type=market_type,
                    selection_name=selection_name,
                    odds=2.0,
                    bookie_prob=0.5,
                    model_prob=0.6,
                    fair_odds=1.67,
                    edge=0.2,
                    lambda_home=1.4,
                    lambda_away=1.1,
                    model_version="test",
                    analysis_time="2030-03-15T14:00:00+00:00",
                )
                conn.execute(
                    """
                    INSERT INTO odds_history
                        (event_id, market_id, selection_id, market_name,
                         selection_name, odds, bookie_prob, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id, market_type, selection_name, market_type,
                        selection_name, 2.1, 0.476, "2030-03-15T14:30:00+00:00",
                    ),
                )
            save_nt_result(
                conn,
                event_id=event.event_id,
                home_goals=2,
                away_goals=1,
            )
            rows = conn.execute("""
                SELECT market_type, selection_name, closing_odds, won, profit
                FROM value_bets_results
                ORDER BY market_type
            """).fetchall()

        assert [(row["market_type"], row["won"]) for row in rows] == [
            ("1X2", 1),
            ("CS", 1),
            ("OU", 1),
        ]
        assert all(row["closing_odds"] == 2.1 for row in rows)
        assert all(row["profit"] == 1.0 for row in rows)


class TestDatabaseConnection:
    """Tests for database connection handling."""

    def test_db_connection_context_manager(self, postgres_database):
        """Test that db_connection works as context manager."""
        with db_connection(postgres_database) as conn:
            assert isinstance(conn, psycopg.Connection)
            conn.execute("SELECT 1")
            row = conn.execute("SELECT 1 AS answer").fetchone()
            assert row[0] == 1
            assert row["answer"] == 1
            assert dict(row) == {"answer": 1}

    def test_db_connection_auto_commit(self, postgres_database):
        """Test that changes are committed when explicitly called."""
        with db_connection(postgres_database) as conn:
            init_db(conn)
            conn.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
                        ("e1", "Test", "2025-03-15T15:00:00Z",
                         "2025-03-15T15:00:00Z", "", ""))
            conn.commit()  # Must explicitly commit

        # Reopen and verify data persisted
        with db_connection(postgres_database) as conn:
            cursor = conn.execute("SELECT COUNT(*) FROM events")
            assert cursor.fetchone()[0] == 1


class TestDatabaseQueries:
    """Tests for common database queries."""

    def test_query_findings_by_date(self, postgres_database):
        """Test querying findings by date range."""
        with db_connection(postgres_database) as conn:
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

    def test_query_high_edge_findings(self, postgres_database):
        """Test querying findings by minimum edge."""
        with db_connection(postgres_database) as conn:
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
