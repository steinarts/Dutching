"""
Pytest configuration and fixtures for Dutching project tests.
"""
import sys
from pathlib import Path

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

import pytest
from unittest.mock import patch, MagicMock


@pytest.fixture
def mock_requests():
    """Mock the requests library for API testing."""
    with patch("api_client.requests") as mock:
        yield mock


@pytest.fixture
def mock_db_connection():
    """Mock database connection for testing without file I/O."""
    mock = MagicMock()
    mock.execute = MagicMock()
    mock.commit = MagicMock()
    mock.close = MagicMock()
    return mock


@pytest.fixture
def sample_event_data():
    """Sample event data from Norsk Tipping API."""
    return {
        "eventId": "2025031515000",
        "eventName": "Liverpool - Manchester United",
        "startTime": "2025-03-15T15:00:00Z",
        "tournament": {
            "id": "1",
            "name": "Premier League"
        }
    }


@pytest.fixture
def sample_market_data():
    """Sample market data from Norsk Tipping API."""
    return {
        "marketId": "m123",
        "eventId": "2025031515000",
        "marketName": "Over/Under 2.5",
        "marketTypeKey": "OU",
        "selections": [
            {
                "selectionId": "s1",
                "selectionName": "Over 2.5",
                "selectionShortName": "O2.5",
                "selectionValue": "",
                "selectionOdds": "1.95"
            },
            {
                "selectionId": "s2",
                "selectionName": "Under 2.5",
                "selectionShortName": "U2.5",
                "selectionValue": "",
                "selectionOdds": "2.10"
            }
        ]
    }


@pytest.fixture
def sample_finding():
    """Sample dutching finding."""
    return {
        "event_name": "Test Match",
        "start_time": "2025-03-15T15:00:00Z",
        "event_id": "e1",
        "target_market_name": "Over/Under 2.5",
        "target_selection_name": "Over 2.5",
        "target_odds": 1.95,
        "cover_selections": [("2-1", 3.5), ("2-2", 4.0)],
        "o_cover": 1.80,
        "edge": 0.083
    }


@pytest.fixture
def sample_football_data_match():
    """Sample match data from football-data.org API."""
    return {
        "id": 400000,
        "utcDate": "2025-03-15T15:00:00Z",
        "status": "FINISHED",
        "homeTeam": {
            "id": 1,
            "name": "Liverpool FC",
            "shortName": "Liverpool"
        },
        "awayTeam": {
            "id": 2,
            "name": "Manchester United FC",
            "shortName": "Man United"
        },
        "score": {
            "fullTime": {
                "home": 2,
                "away": 1
            }
        }
    }


# Pytest configuration
def pytest_configure(config):
    """Configure pytest with custom markers."""
    config.addinivalue_line(
        "markers", "unit: mark test as a unit test"
    )
    config.addinivalue_line(
        "markers", "integration: mark test as an integration test"
    )
    config.addinivalue_line(
        "markers", "slow: mark test as slow"
    )


# Test collection
def pytest_collection_modifyitems(config, items):
    """Modify test collection - add markers based on file location."""
    for item in items:
        # Mark tests in test files as unit tests
        if "test_" in str(item.fspath):
            if "integration" not in item.keywords:
                item.add_marker(pytest.mark.unit)
