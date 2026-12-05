"""Journey records, aggregate statistics and portable result exports."""

import csv
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from statistics import fmean, median, pstdev
from typing import Any

from .models import Elevator, Event, Passenger, PassengerID


@dataclass(frozen=True, slots=True)
class Journey:
    passenger_id: PassengerID
    request_time: int
    pickup_time: int
    dropoff_time: int
    wait_time: int
    ride_time: int
    total_time: int
    elevator_id: int

    @classmethod
    def from_passenger(cls, passenger: Passenger) -> "Journey":
        request = passenger.request
        pickup, dropoff, car = passenger.pickup_time, passenger.dropoff_time, passenger.elevator_id
        if pickup is None or dropoff is None or car is None:
            raise RuntimeError(f"incomplete journey for {request.passenger_id!r}")
        return cls(
            request.passenger_id,
            request.time,
            pickup,
            dropoff,
            pickup - request.time,
            dropoff - pickup,
            dropoff - request.time,
            car,
        )


def distribution(values: Iterable[int]) -> dict[str, float | int]:
    ordered = sorted(values)
    if not ordered:
        return dict.fromkeys(("min", "max", "average", "median", "stddev", "p90", "p95", "p99"), 0)

    def percentile(percent: int) -> float:
        index, remainder = divmod((len(ordered) - 1) * percent, 100)
        upper = min(index + 1, len(ordered) - 1)
        return ordered[index] + (ordered[upper] - ordered[index]) * remainder / 100

    return {
        "min": ordered[0],
        "max": ordered[-1],
        "average": fmean(ordered),
        "median": median(ordered),
        "stddev": pstdev(ordered),
        **{f"p{percent}": percentile(percent) for percent in (90, 95, 99)},
    }


def ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def summarize(
    journeys: Sequence[Journey],
    elevators: Sequence[Elevator],
    duration: int,
    peak_queue: int,
    thresholds: Sequence[int],
) -> dict[str, Any]:
    count = len(journeys)
    waits = [journey.wait_time for journey in journeys]
    fleet_ticks = duration * len(elevators)
    return {
        "passengers_served": count,
        "passengers_unserved": 0,
        "simulation_duration": duration,
        "wait_time": distribution(waits),
        "ride_time": distribution(journey.ride_time for journey in journeys),
        "total_time": distribution(journey.total_time for journey in journeys),
        "total_floors_travelled": sum(car.distance for car in elevators),
        "elevator_utilisation": ratio(sum(car.busy_time for car in elevators), fleet_ticks),
        "seat_utilisation": ratio(
            sum(car.seat_ticks for car in elevators),
            duration * sum(car.capacity for car in elevators),
        ),
        "peak_occupancy": max(car.peak_load for car in elevators),
        "peak_waiting_queue": peak_queue,
        "throughput": ratio(count, duration),
        "stops": sum(car.stops for car in elevators),
        "direction_changes": sum(car.reversals for car in elevators),
        "wait_threshold_percentages": {
            str(limit): 100 * ratio(sum(wait > limit for wait in waits), count)
            for limit in thresholds
        },
        "elevators": [
            {
                "elevator_id": car.elevator_id,
                "distance": car.distance,
                "busy_time": car.busy_time,
                "idle_time": car.idle_time,
                "utilisation": ratio(car.busy_time, duration),
                "seat_utilisation": ratio(car.seat_ticks, car.capacity * duration),
                "peak_occupancy": car.peak_load,
                "stops": car.stops,
                "direction_changes": car.reversals,
            }
            for car in elevators
        ],
    }


def write_csv(path: Path, columns: Sequence[str], rows: Iterable[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


@dataclass(slots=True)
class SimulationResult:
    positions: list[dict[str, int]]
    passengers: list[Journey]
    summary: dict[str, Any]
    events: list[Event]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def export(self, directory: str | Path, *, include_events: bool = False) -> None:
        """Write core artifacts and optionally the assignment and service event log."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        write_csv(directory / "elevator_positions.csv", list(self.positions[0]), self.positions)
        write_csv(
            directory / "passenger_times.csv",
            [field.name for field in fields(Journey)],
            map(asdict, self.passengers),
        )
        (directory / "passenger_summary.json").write_text(
            json.dumps(self.summary, indent=2) + "\n",
            encoding="utf-8",
        )
        if include_events:
            write_csv(
                directory / "elevator_events.csv",
                [field.name for field in fields(Event)],
                map(asdict, self.events),
            )
