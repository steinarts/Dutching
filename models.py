from __future__ import annotations
from dataclasses import dataclass, field


@dataclass
class Selection:
    selection_id: str
    selection_name: str
    selection_short_name: str
    selection_value: str        # "H", "D", "A", or empty
    _odds_raw: str

    def __post_init__(self) -> None:
        try:
            self.odds: float = float(self._odds_raw.replace(",", "."))
        except (ValueError, AttributeError):
            self.odds = 0.0

    @classmethod
    def from_dict(cls, d: dict) -> "Selection":
        return cls(
            selection_id=str(d.get("selectionId", "")),
            selection_name=d.get("selectionName", ""),
            selection_short_name=d.get("selectionShortName", ""),
            selection_value=d.get("selectionValue", ""),
            _odds_raw=str(d.get("selectionOdds", "0")),
        )


@dataclass
class Market:
    market_id: str
    event_id: str
    market_name: str
    market_type_key: str = "UNKNOWN"
    selections: list[Selection] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict, event_id: str) -> "Market":
        return cls(
            market_id=str(d.get("marketId", "")),
            event_id=event_id,
            market_name=d.get("marketName", ""),
        )


@dataclass
class Event:
    event_id: str
    event_name: str
    start_time: str
    tournament_id: str = ""
    tournament_name: str = ""
    markets: list[Market] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "Event":
        tournament = d.get("tournament") or {}
        return cls(
            event_id=str(d.get("eventId", "")),
            event_name=d.get("eventName", ""),
            start_time=d.get("startTime", ""),
            tournament_id=str(tournament.get("id", "")),
            tournament_name=tournament.get("name", ""),
        )

    @property
    def home_name(self) -> str:
        """Home team name, parsed from event_name ('Home - Away' format)."""
        parts = self.event_name.split(" - ", 1)
        return parts[0].strip() if len(parts) == 2 else self.event_name

    @property
    def away_name(self) -> str:
        """Away team name, parsed from event_name ('Home - Away' format)."""
        parts = self.event_name.split(" - ", 1)
        return parts[1].strip() if len(parts) == 2 else ""


@dataclass
class Finding:
    event_name: str
    start_time: str
    event_id: str
    target_market_name: str
    target_selection_name: str
    target_odds: float
    # Correct-score selections used to construct the synthetic odds
    cover_selections: list[tuple[str, float]]
    o_cover: float
    edge: float
    # Model metadata
    model_family: str = ""   # "OU_DUTCH" | "RESULT_OU_DUTCH" | "BTTS_DUTCH"
    market_group: str = ""   # "OU" | "RESULT_OU" | "BTTS"
    ou_line: str = ""        # "1.5" | "2.5" | "3.5"  (empty for non-OU)
    model_tag: str = ""      # strategy version tag, e.g. "U25_POISSON_V2_1"
    lambda_home: float | None = None  # Poisson lambda for home team (logged, not filtered on)
    lambda_away: float | None = None  # Poisson lambda for away team (logged, not filtered on)
    # NegBin advisory metadata (logged, not filtered on yet — building dataset)
    lambda_negbin_h: float | None = None  # NegBin mean for home team
    lambda_negbin_a: float | None = None  # NegBin mean for away team
    k_negbin: float | None = None         # NegBin dispersion (low = fat tails)
    edge_negbin: float | None = None      # Edge on the bet selection from NegBin fit
