"""
Tests for models module - data structures and validation.
"""
import pytest
from models import Selection, Market, Event, Finding


class TestSelection:
    """Tests for Selection data model."""

    def test_selection_creation(self):
        """Test basic selection creation."""
        sel = Selection(
            selection_id="123",
            selection_name="Over 2.5",
            selection_short_name="O2.5",
            selection_value="",
            _odds_raw="1.95"
        )
        assert sel.selection_id == "123"
        assert sel.odds == 1.95

    def test_selection_odds_parsing(self):
        """Test odds parsing with comma (European format)."""
        sel = Selection(
            selection_id="1",
            selection_name="Test",
            selection_short_name="T",
            selection_value="",
            _odds_raw="2,50"
        )
        assert sel.odds == 2.50

    def test_selection_invalid_odds(self):
        """Test that invalid odds default to 0.0."""
        sel = Selection(
            selection_id="1",
            selection_name="Test",
            selection_short_name="T",
            selection_value="",
            _odds_raw="invalid"
        )
        assert sel.odds == 0.0

    def test_selection_from_dict(self):
        """Test creating selection from dictionary."""
        data = {
            "selectionId": "456",
            "selectionName": "Under 2.5",
            "selectionShortName": "U2.5",
            "selectionValue": "",
            "selectionOdds": "2.10"
        }
        sel = Selection.from_dict(data)
        assert sel.selection_id == "456"
        assert sel.selection_name == "Under 2.5"
        assert sel.odds == 2.10

    def test_selection_from_dict_missing_fields(self):
        """Test that missing fields are handled gracefully."""
        data = {}
        sel = Selection.from_dict(data)
        assert sel.selection_id == ""
        assert sel.odds == 0.0


class TestMarket:
    """Tests for Market data model."""

    def test_market_creation(self):
        """Test basic market creation."""
        market = Market(
            market_id="m1",
            event_id="e1",
            market_name="Over/Under",
            market_type_key="OU"
        )
        assert market.market_id == "m1"
        assert market.event_id == "e1"
        assert market.market_name == "Over/Under"
        assert market.selections == []

    def test_market_from_dict(self):
        """Test creating market from dictionary."""
        data = {
            "marketId": "m2",
            "marketName": "Correct Score"
        }
        market = Market.from_dict(data, "e2")
        assert market.market_id == "m2"
        assert market.event_id == "e2"
        assert market.market_name == "Correct Score"

    def test_market_with_selections(self):
        """Test market with multiple selections."""
        sel1 = Selection("s1", "Over 2.5", "O2.5", "", "1.95")
        sel2 = Selection("s2", "Under 2.5", "U2.5", "", "2.10")

        market = Market(
            market_id="m1",
            event_id="e1",
            market_name="Over/Under",
            selections=[sel1, sel2]
        )
        assert len(market.selections) == 2


class TestEvent:
    """Tests for Event data model."""

    def test_event_creation(self):
        """Test basic event creation."""
        event = Event(
            event_id="e1",
            event_name="Liverpool - Manchester United",
            start_time="2025-03-15T15:00:00Z"
        )
        assert event.event_id == "e1"
        assert event.event_name == "Liverpool - Manchester United"

    def test_event_home_away_parsing(self):
        """Test parsing of home and away team names."""
        event = Event(
            event_id="e1",
            event_name="Liverpool - Manchester United",
            start_time="2025-03-15T15:00:00Z"
        )
        assert event.home_name == "Liverpool"
        assert event.away_name == "Manchester United"

    def test_event_home_away_with_spaces(self):
        """Test parsing with extra spaces."""
        event = Event(
            event_id="e1",
            event_name="  Chelsea  -  Arsenal  ",
            start_time="2025-03-15T15:00:00Z"
        )
        assert event.home_name == "Chelsea"
        assert event.away_name == "Arsenal"

    def test_event_from_dict(self):
        """Test creating event from dictionary."""
        data = {
            "eventId": "e2",
            "eventName": "Bayern Munich - Borussia Dortmund",
            "startTime": "2025-03-16T20:30:00Z",
            "tournament": {
                "id": "t1",
                "name": "Bundesliga"
            }
        }
        event = Event.from_dict(data)
        assert event.event_id == "e2"
        assert event.tournament_id == "t1"
        assert event.tournament_name == "Bundesliga"

    def test_event_from_dict_no_tournament(self):
        """Test event without tournament info."""
        data = {
            "eventId": "e3",
            "eventName": "Team A - Team B",
            "startTime": "2025-03-17T19:00:00Z"
        }
        event = Event.from_dict(data)
        assert event.tournament_id == ""
        assert event.tournament_name == ""

    def test_event_with_markets(self):
        """Test event with multiple markets."""
        market1 = Market("m1", "e1", "Over/Under")
        market2 = Market("m2", "e1", "Correct Score")

        event = Event(
            event_id="e1",
            event_name="Liverpool - Manchester",
            start_time="2025-03-15T15:00:00Z",
            markets=[market1, market2]
        )
        assert len(event.markets) == 2


class TestFinding:
    """Tests for Finding data model - dutching opportunities."""

    def test_finding_creation_minimal(self):
        """Test creating finding with minimal required fields."""
        finding = Finding(
            event_name="Liverpool - Manchester",
            start_time="2025-03-15T15:00:00Z",
            event_id="e1",
            target_market_name="Over/Under 2.5",
            target_selection_name="Over 2.5",
            target_odds=1.95,
            cover_selections=[("2-1", 3.5), ("2-2", 4.0)],
            o_cover=1.80,
            edge=0.083
        )
        assert finding.event_id == "e1"
        assert finding.target_odds == 1.95
        assert finding.edge == 0.083

    def test_finding_with_model_metadata(self):
        """Test finding with full model metadata."""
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
            model_family="OU_DUTCH",
            market_group="OU",
            ou_line="2.5",
            model_tag="U25_POISSON_V2_1",
            lambda_home=1.5,
            lambda_away=1.2
        )
        assert finding.model_family == "OU_DUTCH"
        assert finding.lambda_home == 1.5

    def test_finding_negative_edge(self):
        """Test that negative edges (losing opportunities) are still valid."""
        finding = Finding(
            event_name="Test",
            start_time="2025-03-15T15:00:00Z",
            event_id="e1",
            target_market_name="Over/Under",
            target_selection_name="Over",
            target_odds=1.90,
            cover_selections=[("2-2", 4.0)],
            o_cover=2.00,
            edge=-0.05  # Negative edge
        )
        assert finding.edge < 0
