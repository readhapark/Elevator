"""Matched, seeded comparisons with separate simulated and wall-clock measurements."""

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from statistics import fmean
from time import perf_counter

from .analytics import write_csv
from .config import ALGORITHMS, FAIRNESS_POLICIES
from .simulation import simulate
from .workload import generate_requests


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    name: str
    num_elevators: int = 3
    num_floors: int = 20
    max_passengers: int = 4
    passengers: int = 50
    arrival_rate: float = 0.5
    arrival_duration: int | None = None
    traffic: str = "mixed"
    express_stops: dict[int, list[int]] = field(default_factory=dict)
    aging_weight: float = 1.0
    starvation_threshold: int | None = None


def default_cases() -> list[BenchmarkCase]:
    base = BenchmarkCase("baseline")
    return [
        base,
        *(replace(base, name=f"fleet_{size}", num_elevators=size) for size in (1, 2, 5, 10)),
        *(replace(base, name=f"capacity_{size}", max_passengers=size) for size in (2, 8, 12)),
        *(replace(base, name=f"floors_{size}", num_floors=size) for size in (10, 50)),
        *(
            replace(base, name=pattern, traffic=pattern)
            for pattern in (
                "morning_rush",
                "evening_rush",
                "uniform",
                "burst",
                "high_demand",
                "skewed",
            )
        ),
        replace(base, name="sparse", arrival_rate=0.12),
        replace(base, name="express", express_stops={2: [0, 5, 10, 15, 19]}),
    ]


@dataclass(slots=True)
class BenchmarkResult:
    rows: list[dict]
    waits_by_algorithm: dict[str, list[int]]

    def export(self, directory: str | Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        write_csv(directory / "benchmark_results.csv", list(self.rows[0]), self.rows)
        comparison = comparison_table(self.rows, ("algorithm", "fairness"))
        write_csv(directory / "benchmark_comparison.csv", list(comparison[0]), comparison)


def run_benchmarks(
    cases: Iterable[BenchmarkCase] | None = None,
    *,
    seeds: Sequence[int] = (7, 42, 83),
    algorithms: Sequence[str] = ALGORITHMS,
    policies: Sequence[str] = FAIRNESS_POLICIES,
) -> BenchmarkResult:
    cases = list(default_cases() if cases is None else cases)
    if not cases or not seeds or not algorithms or not policies:
        raise ValueError("benchmarks require cases, seeds, algorithms and fairness policies")
    if len({case.name for case in cases}) != len(cases):
        raise ValueError("benchmark case names must be unique")
    rows = []
    waits = {algorithm: [] for algorithm in algorithms}
    for case in cases:
        for seed in seeds:
            requests = generate_requests(
                case.passengers,
                case.num_floors,
                arrival_rate=case.arrival_rate,
                arrival_duration=case.arrival_duration,
                traffic=case.traffic,
                seed=seed,
            )
            for algorithm in algorithms:
                for policy in policies:
                    start = perf_counter()
                    result = simulate(
                        requests,
                        case.num_elevators,
                        case.num_floors,
                        case.max_passengers,
                        algorithm,
                        fairness=policy,
                        express_stops=case.express_stops,
                        aging_weight=case.aging_weight,
                        starvation_threshold=case.starvation_threshold,
                    )
                    seconds = perf_counter() - start
                    summary = result.summary
                    wait = summary["wait_time"]
                    waits[algorithm].extend(journey.wait_time for journey in result.passengers)
                    rows.append(
                        {
                            "case": case.name,
                            "seed": seed,
                            "algorithm": algorithm,
                            "fairness": policy,
                            "elevators": case.num_elevators,
                            "floors": case.num_floors,
                            "capacity": case.max_passengers,
                            "passengers": case.passengers,
                            "arrivals": case.arrival_rate,
                            "arrival_duration": case.arrival_duration,
                            "traffic": case.traffic,
                            "express": bool(case.express_stops),
                            "express_stops": json.dumps(case.express_stops, sort_keys=True),
                            "aging_weight": case.aging_weight,
                            "starvation_threshold": case.starvation_threshold,
                            "average_wait": wait["average"],
                            "maximum_wait": wait["max"],
                            "median_wait": wait["median"],
                            "p95_wait": wait["p95"],
                            "wait_stddev": wait["stddev"],
                            "average_total_time": summary["total_time"]["average"],
                            "distance": summary["total_floors_travelled"],
                            "utilisation": summary["elevator_utilisation"],
                            "simulation_ticks": summary["simulation_duration"],
                            "runtime_seconds": seconds,
                        }
                    )
    return BenchmarkResult(rows, waits)


METRICS = (
    "average_wait",
    "maximum_wait",
    "median_wait",
    "p95_wait",
    "wait_stddev",
    "average_total_time",
    "distance",
    "utilisation",
    "simulation_ticks",
    "runtime_seconds",
)


def comparison_table(rows: Iterable[dict], group_by: Sequence[str]) -> list[dict]:
    """Aggregate with equal weight per run, including per-run tail statistics."""
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        groups.setdefault(tuple(row[field] for field in group_by), []).append(row)
    return [
        {
            **dict(zip(group_by, key, strict=True)),
            "runs": len(group),
            **{metric: fmean(row[metric] for row in group) for metric in METRICS},
        }
        for key, group in groups.items()
    ]


def read_cases(path: Path) -> list[BenchmarkCase]:
    """Read custom case options from a JSON array."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError("benchmark cases must be a JSON array of objects")
    valid = {item.name for item in fields(BenchmarkCase)}
    for row in data:
        if "name" not in row or row.keys() - valid:
            raise ValueError("benchmark cases require a name and recognised options")
        if not isinstance(row["name"], str) or not row["name"]:
            raise ValueError("benchmark case name must be a nonempty string")
        if "express_stops" in row:
            if not isinstance(row["express_stops"], dict):
                raise ValueError("benchmark express_stops must map elevator IDs to floors")
            row["express_stops"] = {
                int(car): floors for car, floors in row["express_stops"].items()
            }
    return [BenchmarkCase(**row) for row in data]
