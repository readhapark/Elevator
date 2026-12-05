"""Command-line entry point for simulations and reproducible comparisons."""

import argparse
import csv
import json
from pathlib import Path

from .benchmark import read_cases, run_benchmarks
from .config import ALGORITHMS, FAIRNESS_POLICIES
from .simulation import simulate
from .visualization import benchmark_charts, simulation_charts
from .workload import TRAFFIC, generate_requests


def read_requests(path: Path) -> list[dict]:
    if path.suffix.lower() == ".json":
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise ValueError("JSON input must be an array of requests")
        return rows
    if path.suffix.lower() != ".csv":
        raise ValueError("request input must use .csv or .json")
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        numeric = {"time", "source_floor", "destination_floor"}
        expected = numeric | {"passenger_id"}
        if (
            len(reader.fieldnames or ()) != len(expected)
            or set(reader.fieldnames or ()) != expected
        ):
            raise ValueError(f"CSV input requires columns {', '.join(sorted(expected))}")
        requests = []
        for line, row in enumerate(reader, start=2):
            try:
                if None in row:
                    raise ValueError("unexpected extra field")
                requests.append(
                    {key: int(value) if key in numeric else value for key, value in row.items()}
                )
            except (TypeError, ValueError) as error:
                raise ValueError(f"invalid CSV request on line {line}: {error}") from error
        return requests


def floor_map(raw: str) -> dict[int, list[int]]:
    try:
        data = json.loads(raw)
        return {int(car): floors for car, floors in data.items()}
    except (ValueError, AttributeError) as error:
        raise argparse.ArgumentTypeError(
            "expected a JSON object mapping elevator IDs to floors"
        ) from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="CSV or JSON requests")
    parser.add_argument("--output", type=Path, default=Path("output"))
    parser.add_argument("--elevators", type=int, default=3)
    parser.add_argument("--floors", type=int, default=20)
    parser.add_argument("--capacity", type=int, default=4)
    parser.add_argument("--algorithm", choices=ALGORITHMS, default="nearest_car")
    parser.add_argument("--fairness", choices=FAIRNESS_POLICIES, default="fifo")
    parser.add_argument("--aging-weight", type=float, default=1.0)
    parser.add_argument("--starvation-threshold", type=int)
    parser.add_argument("--initial-positions", nargs="+", type=int)
    parser.add_argument("--travel-time", type=int, default=1)
    parser.add_argument("--door-duration", type=int, default=0)
    parser.add_argument("--express-stops", type=floor_map, default={})
    parser.add_argument("--zones", type=floor_map, default={})
    parser.add_argument("--wait-thresholds", nargs="+", type=int, default=(10, 30, 60))
    parser.add_argument("--passengers", type=int, default=100)
    parser.add_argument("--traffic", choices=TRAFFIC, default="mixed")
    parser.add_argument("--arrival-rate", type=float, default=0.5)
    parser.add_argument("--arrival-duration", type=int)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--events", action="store_true", help="also export timestamped events")
    parser.add_argument("--charts", action="store_true")
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--cases", type=Path, help="custom benchmark cases JSON file")
    parser.add_argument("--benchmark-seeds", nargs="+", type=int, default=(7, 42, 83))
    args = parser.parse_args(argv)

    try:
        if args.benchmark:
            cases = read_cases(args.cases) if args.cases else None
            benchmark = run_benchmarks(cases, seeds=args.benchmark_seeds)
            benchmark.export(args.output)
            if args.charts:
                benchmark_charts(benchmark, args.output)
            print(f"Completed {len(benchmark.rows)} benchmark runs. Results in {args.output}")
            return 0
        if args.cases:
            parser.error("--cases requires --benchmark")
        requests = (
            read_requests(args.input)
            if args.input
            else generate_requests(
                args.passengers,
                args.floors,
                arrival_rate=args.arrival_rate,
                arrival_duration=args.arrival_duration,
                traffic=args.traffic,
                seed=args.seed,
            )
        )
        result = simulate(
            requests,
            args.elevators,
            args.floors,
            args.capacity,
            args.algorithm,
            fairness=args.fairness,
            aging_weight=args.aging_weight,
            starvation_threshold=args.starvation_threshold,
            initial_positions=args.initial_positions,
            travel_time_per_floor=args.travel_time,
            door_duration=args.door_duration,
            express_stops=args.express_stops,
            zones=args.zones,
            wait_thresholds=args.wait_thresholds,
        )
        result.export(args.output, include_events=args.events)
        if args.charts:
            simulation_charts(result, args.output)
        print(
            f"Served {len(result.passengers)} passengers in "
            f"{result.summary['simulation_duration']} ticks. Results in {args.output}"
        )
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
