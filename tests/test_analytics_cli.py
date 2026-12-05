import csv
import json
from dataclasses import replace

import pytest

from elevator_system.analytics import distribution
from elevator_system.benchmark import BenchmarkCase, comparison_table, run_benchmarks
from elevator_system.cli import main
from elevator_system.workload import TRAFFIC, generate_requests


def test_distribution():
    stats = distribution([100, 0, 10, 20])
    assert stats["min"] == 0
    assert stats["max"] == 100
    assert stats["average"] == 32.5
    assert stats["median"] == 15
    assert stats["stddev"] == pytest.approx(39.6074488)
    assert stats["p90"] == 76
    assert stats["p95"] == 88
    assert stats["p99"] == 97.6


@pytest.mark.parametrize("suffix", ["csv", "json"])
def test_cli_request_file_and_outputs(tmp_path, suffix):
    path = tmp_path / f"requests.{suffix}"
    item = {"time": 2, "passenger_id": "007", "source_floor": 0, "destination_floor": 2}
    if suffix == "json":
        path.write_text(json.dumps([item]), encoding="utf-8")
    else:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(item))
            writer.writeheader()
            writer.writerow(item)
    output = tmp_path / "results"
    assert (
        main(["--input", str(path), "--elevators", "1", "--output", str(output), "--events"]) == 0
    )
    with (output / "passenger_times.csv").open(newline="", encoding="utf-8") as stream:
        (passenger,) = csv.DictReader(stream)
    assert passenger["passenger_id"] == "007"
    assert passenger["wait_time"] == "0"
    assert passenger["ride_time"] == "2"
    with (output / "elevator_positions.csv").open(newline="", encoding="utf-8") as stream:
        positions = [(int(row["time"]), int(row["elevator_0"])) for row in csv.DictReader(stream)]
    assert positions == [(0, 0), (1, 0), (2, 0), (3, 1), (4, 2)]
    summary = json.loads((output / "passenger_summary.json").read_text())
    assert summary["passengers_served"] == 1


@pytest.mark.parametrize("pattern", TRAFFIC)
def test_workloads_are_reproducible_and_within_horizon(pattern):
    first = generate_requests(100, 20, traffic=pattern, arrival_duration=15)
    assert first == generate_requests(100, 20, traffic=pattern, arrival_duration=15)
    assert len({request.passenger_id for request in first}) == 100
    assert all(request.source_floor != request.destination_floor for request in first)
    assert all(0 <= request.time < 15 for request in first)
    if pattern == "morning_rush":
        assert sum(request.source_floor == 0 for request in first) >= 75
    if pattern == "burst":
        assert all(request.time == 0 for request in first)


def test_rate_and_express_comparisons_keep_journeys_matched():
    common = generate_requests(15, 8, arrival_rate=0.5)
    busy = generate_requests(15, 8, arrival_rate=2)
    assert common[-1].time > busy[-1].time
    assert [r.source_floor for r in common] == [r.source_floor for r in busy]
    assert [r.destination_floor for r in common] == [r.destination_floor for r in busy]


def test_benchmark_rows_and_exports(tmp_path):
    standard = BenchmarkCase("baseline", num_floors=8, passengers=12)
    express = replace(standard, name="express", express_stops={2: [0, 3, 7]})
    result = run_benchmarks([standard, express], seeds=(7, 42), policies=("fifo",))
    assert len(result.rows) == 12
    assert all(row["runtime_seconds"] > 0 and row["simulation_ticks"] > 0 for row in result.rows)
    assert set(result.waits_by_algorithm) == {"round_robin", "nearest_car", "zone_based"}
    assert all(len(waits) == 48 for waits in result.waits_by_algorithm.values())
    assert all(row["runs"] == 4 for row in comparison_table(result.rows, ("algorithm",)))
    result.export(tmp_path)
    assert len((tmp_path / "benchmark_results.csv").read_text().splitlines()) == 13
    assert len((tmp_path / "benchmark_comparison.csv").read_text().splitlines()) == 4
