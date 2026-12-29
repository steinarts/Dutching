"""
Tests for dutch_math module - arbitrage calculations.
"""
import pytest
from dutch_math import o_cover, edge, compute_dutching


class TestOCover:
    """Tests for o_cover() function - synthetic odds calculation."""

    def test_simple_dutch(self):
        """Test basic dutching of two odds."""
        odds = [2.0, 3.0]
        # 1/(1/2 + 1/3) = 1/(0.5 + 0.333) = 1/0.833 = 1.2
        result = o_cover(odds)
        assert abs(result - 1.2) < 0.001

    def test_three_odds(self):
        """Test dutching with three odds."""
        odds = [2.0, 2.0, 2.0]
        # 1/(1/2 + 1/2 + 1/2) = 1/1.5 = 0.667
        result = o_cover(odds)
        assert abs(result - 0.667) < 0.001

    def test_equal_odds(self):
        """Test with equal odds."""
        odds = [2.5, 2.5, 2.5]
        # 1/(1/2.5 + 1/2.5 + 1/2.5) = 1/(0.4*3) = 1/1.2 = 0.833
        result = o_cover(odds)
        assert abs(result - 0.833) < 0.001

    def test_single_odd(self):
        """Test with single odd - should return same value."""
        odds = [2.0]
        result = o_cover(odds)
        assert result == 2.0

    def test_invalid_odds_below_one(self):
        """Test that odds <= 1.0 are skipped."""
        odds = [2.0, 1.0, 3.0]
        # Should ignore 1.0: 1/(1/2 + 1/3) = 1.2
        result = o_cover(odds)
        assert abs(result - 1.2) < 0.001

    def test_all_invalid_odds_raises(self):
        """Test that all invalid odds raise ValueError."""
        with pytest.raises(ValueError, match="No valid odds"):
            o_cover([1.0, 0.5, 0.0])

    def test_empty_list_raises(self):
        """Test that empty list raises ValueError."""
        with pytest.raises(ValueError, match="No valid odds"):
            o_cover([])

    def test_negative_odds_treated_as_invalid(self):
        """Test that negative odds are filtered out."""
        odds = [-2.0, 2.0, 3.0]
        result = o_cover(odds)
        assert abs(result - 1.2) < 0.001


class TestEdge:
    """Tests for edge() function - profitability calculation."""

    def test_positive_edge(self):
        """Test when target odds > cover odds."""
        target = 2.0
        cover = 1.5
        # edge = 2.0 / 1.5 - 1 = 0.333
        result = edge(target, cover)
        assert abs(result - 0.333) < 0.001

    def test_zero_edge(self):
        """Test when target odds = cover odds."""
        target = 2.0
        cover = 2.0
        result = edge(target, cover)
        assert result == 0.0

    def test_negative_edge(self):
        """Test when target odds < cover odds."""
        target = 1.5
        cover = 2.0
        # edge = 1.5 / 2.0 - 1 = -0.25
        result = edge(target, cover)
        assert abs(result - (-0.25)) < 0.001

    def test_high_edge(self):
        """Test with high profitability."""
        target = 5.0
        cover = 2.0
        # edge = 5.0 / 2.0 - 1 = 1.5 (150% profit)
        result = edge(target, cover)
        assert abs(result - 1.5) < 0.001


class TestComputeDutching:
    """Tests for compute_dutching() - combined calculation with rounding."""

    def test_standard_calculation(self):
        """Test standard dutching calculation."""
        target = 2.5
        cover_odds = [2.0, 3.0]
        oc, e = compute_dutching(target, cover_odds)

        # Verify rounding to 4 decimals
        assert isinstance(oc, float)
        assert isinstance(e, float)
        assert len(str(oc).split(".")[-1]) <= 4
        assert len(str(e).split(".")[-1]) <= 4

    def test_high_edge_opportunity(self):
        """Test a profitable dutching opportunity."""
        target = 3.0
        cover_odds = [2.0, 2.0]
        oc, e = compute_dutching(target, cover_odds)

        assert oc > 0
        assert e > 0  # Should be profitable

    def test_invalid_odds_in_compute(self):
        """Test that invalid odds raise ValueError."""
        target = 2.5
        cover_odds = [1.0, 0.5]

        with pytest.raises(ValueError, match="No valid odds"):
            compute_dutching(target, cover_odds)

    def test_rounding(self):
        """Test that results are rounded to 4 decimal places."""
        target = 2.123456
        cover_odds = [3.123456, 2.654321]
        oc, e = compute_dutching(target, cover_odds)

        # Check string representation doesn't exceed 4 decimals
        oc_str = f"{oc:.10f}".rstrip("0")
        e_str = f"{e:.10f}".rstrip("0")

        assert len(oc_str.split(".")[-1]) <= 4
        assert len(e_str.split(".")[-1]) <= 4

    def test_realistic_dutching_scenario(self):
        """Test a realistic betting scenario."""
        # Over 2.5 goals at 1.95
        target_ou = 1.95
        # Correct score selections for Over 2.5
        cs_odds = [3.5, 4.0, 4.5, 5.0]  # Various scores with >2.5 goals

        oc, e = compute_dutching(target_ou, cs_odds)

        # Should produce reasonable values
        assert 0 < oc < 5.0
        assert -1.0 < e < 2.0
