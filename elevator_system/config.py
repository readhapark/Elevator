"""Validated building, dispatch and timing configuration."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from math import isfinite
from types import MappingProxyType


def integer(value: object, name: str, minimum: int = 0, maximum: int | None = None) -> int:
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        bounds = f"{minimum} through {maximum}" if maximum is not None else f"at least {minimum}"
        raise ValueError(f"{name} must be an integer ({bounds})")
    return value


ALGORITHMS = ("round_robin", "nearest_car", "zone_based")
FAIRNESS_POLICIES = ("fifo", "efficiency", "aging")


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    """Floors are zero-based and all durations are whole simulation ticks."""

    num_elevators: int = 1
    num_floors: int = 10
    max_passengers: int = 4
    algorithm: str = "nearest_car"
    initial_positions: Sequence[int] | None = None
    travel_time_per_floor: int = 1
    door_duration: int = 0
    express_stops: Mapping[int, Collection[int]] = field(default_factory=dict)
    zones: Mapping[int, Collection[int]] = field(default_factory=dict)
    fairness: str = "fifo"
    aging_weight: float = 1.0
    starvation_threshold: int | None = None
    wait_thresholds: Collection[int] = (10, 30, 60)

    def __post_init__(self) -> None:
        integer(self.num_elevators, "num_elevators", 1)
        integer(self.num_floors, "num_floors", 1)
        integer(self.max_passengers, "max_passengers", 1)
        integer(self.travel_time_per_floor, "travel_time_per_floor", 1)
        integer(self.door_duration, "door_duration")
        if self.algorithm not in ALGORITHMS:
            raise ValueError(f"unknown algorithm {self.algorithm!r}; choose from {ALGORITHMS}")
        if self.fairness not in FAIRNESS_POLICIES:
            raise ValueError(
                f"unknown fairness policy {self.fairness!r}; choose from {FAIRNESS_POLICIES}"
            )
        if (
            type(self.aging_weight) not in (int, float)
            or self.aging_weight < 0
            or (isinstance(self.aging_weight, float) and not isfinite(self.aging_weight))
        ):
            raise ValueError("aging_weight must be a finite nonnegative number")
        if self.starvation_threshold is not None:
            integer(self.starvation_threshold, "starvation_threshold")

        for name in ("express_stops", "zones"):
            mapping = getattr(self, name)
            if not isinstance(mapping, Mapping):
                raise ValueError(f"{name} must map elevator IDs to floor collections")
            normalised = {}
            for elevator_id, floors in mapping.items():
                integer(elevator_id, f"{name} elevator ID", 0, self.num_elevators - 1)
                if not isinstance(floors, Collection) or not floors:
                    raise ValueError(f"{name}[{elevator_id}] must contain at least one floor")
                normalised[elevator_id] = frozenset(self.floor(floor, name) for floor in floors)
            object.__setattr__(self, name, MappingProxyType(normalised))

        positions = self.initial_positions
        if positions is None:
            positions = tuple(
                min(self.express_stops.get(i, (0,))) for i in range(self.num_elevators)
            )
        if not isinstance(positions, Sequence) or len(positions) != self.num_elevators:
            raise ValueError("initial_positions must contain one floor per elevator")
        for floor in positions:
            self.floor(floor, "initial_positions")
        object.__setattr__(self, "initial_positions", tuple(positions))
        if not isinstance(self.wait_thresholds, Collection):
            raise ValueError("wait_thresholds must contain nonnegative integers")
        object.__setattr__(
            self,
            "wait_thresholds",
            tuple(sorted({integer(limit, "wait threshold") for limit in self.wait_thresholds})),
        )

    def floor(self, value: object, name: str) -> int:
        return integer(value, name, 0, self.num_floors - 1)
