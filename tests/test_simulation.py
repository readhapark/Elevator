import pytest

from elevator_system import Request, SimulationConfig, simulate
from elevator_system.config import ALGORITHMS, FAIRNESS_POLICIES
from elevator_system.models import Passenger
from elevator_system.simulation import Simulation
from elevator_system.workload import generate_requests


def test_single_journey_and_utilisation():
    result = simulate([Request(2, "a", 1, 3)], num_floors=4, max_passengers=2)
    (journey,) = result.passengers
    assert (journey.pickup_time, journey.dropoff_time) == (3, 5)
    assert (journey.wait_time, journey.ride_time, journey.total_time) == (1, 2, 3)
    assert [row["elevator_0"] for row in result.positions] == [0, 0, 0, 1, 2, 3]
    summary = result.summary
    assert summary["elevator_utilisation"] == pytest.approx(3 / 5)
    assert summary["seat_utilisation"] == pytest.approx(2 / 10)
    assert summary["elevators"][0]["idle_time"] == 2
    assert summary["stops"] == 2
    assert summary["total_floors_travelled"] == 3
    assert summary["wait_time"]["p95"] == 1


def test_configured_timing_in_both_directions():
    result = simulate(
        [Request(0, "a", 2, 0)],
        initial_positions=(2,),
        travel_time_per_floor=3,
        door_duration=2,
    )
    assert [row["elevator_0"] for row in result.positions] == [2, 2, 2, 2, 2, 1, 1, 1, 0]
    assert result.passengers[0].ride_time == 8


def test_empty_workload_exports(tmp_path):
    result = simulate([], num_elevators=2, num_floors=1)
    assert result.positions == [{"time": 0, "elevator_0": 0, "elevator_1": 0}]
    assert result.passengers == result.events == []
    assert result.summary["simulation_duration"] == result.summary["throughput"] == 0
    assert set(result.summary["wait_time"].values()) == {0}
    result.export(tmp_path, include_events=True)
    assert {path.name for path in tmp_path.iterdir()} == {
        "elevator_positions.csv",
        "passenger_times.csv",
        "passenger_summary.json",
        "elevator_events.csv",
    }
    assert len((tmp_path / "passenger_times.csv").read_text().splitlines()) == 1


@pytest.mark.parametrize("algorithm", ALGORITHMS)
@pytest.mark.parametrize("fairness", FAIRNESS_POLICIES)
def test_online_prefix_and_simulation_invariants(algorithm, fairness):
    common = generate_requests(22, 10, traffic="burst", seed=83)
    first = [Request(7, 1, 3, 0), *common, Request(100, 2, 4, 7)]
    changed = [*common, Request(7, 1, 3, 0), Request(10, 2, 7, 0), Request(11, 3, 0, 8)]
    options = dict(
        num_elevators=3,
        num_floors=10,
        max_passengers=3,
        initial_positions=(0, 2, 4),
        algorithm=algorithm,
        fairness=fairness,
        starvation_threshold=10,
        travel_time_per_floor=2,
        door_duration=2,
        express_stops={2: {0, 4, 7, 9}},
    )
    before = simulate(first, **options)
    after = simulate(changed, **options)
    assert before.positions[:10] == after.positions[:10]
    assert [event for event in before.events if event.time < 10] == [
        event for event in after.events if event.time < 10
    ]
    assert before.to_dict() == simulate(first, **options).to_dict()
    assert after.summary["passengers_served"] == len(changed)
    assert after.summary["passengers_unserved"] == 0
    assert [row["time"] for row in after.positions] == list(range(len(after.positions)))
    for key in ("elevator_0", "elevator_1", "elevator_2"):
        positions = [row[key] for row in after.positions]
        assert all(0 <= floor < 10 for floor in positions)
        changes = [i for i in range(1, len(positions)) if positions[i] != positions[i - 1]]
        assert all(abs(positions[i] - positions[i - 1]) == 1 for i in changes)
        assert all(right - left >= 2 for left, right in zip(changes, changes[1:], strict=False))
    requests = {request.passenger_id: request for request in changed}
    onboard = [set() for _ in range(3)]
    lifecycle = {identifier: [] for identifier in requests}
    for event in after.events:
        assert 0 <= event.load <= 3
        if event.kind == "stop":
            assert len(onboard[event.elevator_id]) == event.load
            continue
        lifecycle[event.passenger_id].append(event.kind)
        request = requests[event.passenger_id]
        assert event.time >= request.time
        if event.kind == "pickup":
            assert event.floor == request.source_floor
            onboard[event.elevator_id].add(event.passenger_id)
            assert len(onboard[event.elevator_id]) <= 3
        if event.kind == "dropoff":
            assert event.floor == request.destination_floor
            onboard[event.elevator_id].remove(event.passenger_id)
    assert not any(onboard)
    assert all(events == ["assigned", "pickup", "dropoff"] for events in lifecycle.values())
    for journey in after.passengers:
        assert journey.wait_time >= 0 and journey.ride_time > 0
        assert journey.total_time == journey.wait_time + journey.ride_time


def test_progress_guard(monkeypatch):
    def stalled(*args):
        return []

    monkeypatch.setattr("elevator_system.schedulers.Dispatcher.dispatch", stalled)
    with pytest.raises(RuntimeError, match="stalled at t=0"):
        simulate([Request(0, "blocked", 1, 2)])


@pytest.mark.parametrize(
    ("request_values", "message"),
    [
        ((-1, "a", 0, 1), "time"),
        ((0, "a", -1, 1), "source_floor"),
        ((0, "a", 0, 10), "destination_floor"),
        ((0, "a", 1, 1), "must differ"),
        ((0, True, 0, 1), "passenger_id"),
        ((False, "a", 0, 1), "time"),
    ],
)
def test_validation_requests(request_values, message):
    with pytest.raises(ValueError, match=message):
        simulate([Request(*request_values)])


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"num_elevators": 0}, "num_elevators"),
        ({"num_floors": 0}, "num_floors"),
        ({"max_passengers": 0}, "max_passengers"),
        ({"algorithm": "unknown"}, "algorithm"),
        ({"fairness": "unknown"}, "fairness"),
        ({"initial_positions": (0, 1)}, "one floor per elevator"),
        ({"initial_positions": (10,)}, "initial_positions"),
        ({"express_stops": {1: {0, 2}}}, "elevator ID"),
        ({"express_stops": {0: {0, 20}}}, "express_stops"),
        ({"express_stops": {0: set()}}, "at least one floor"),
        ({"zones": {0: {20}}}, "zones"),
        ({"door_duration": -1}, "door_duration"),
        ({"travel_time_per_floor": 0}, "travel_time_per_floor"),
        ({"aging_weight": float("inf")}, "aging_weight"),
        ({"starvation_threshold": -1}, "starvation_threshold"),
        ({"wait_thresholds": (-1,)}, "wait threshold"),
    ],
)
def test_invalid_config(options, message):
    with pytest.raises(ValueError, match=message):
        simulate([], **options)


def test_duplicate_id_and_missing_mapping_fields():
    with pytest.raises(ValueError, match="duplicate passenger ID"):
        simulate([Request(0, "a", 0, 1), Request(1, "a", 1, 0)])
    with pytest.raises(ValueError, match="destination_floor"):
        simulate([{"time": 0, "source_floor": 0, "passenger_id": "p"}])


def test_passenger_lifecycle_rejects_invalid_transitions():
    car = Simulation([Request(0, "a", 0, 1)], SimulationConfig()).elevators[0]
    assert car.available_capacity == car.capacity
    passenger = Passenger(Request(2, "a", 0, 1))
    with pytest.raises(RuntimeError, match="before drop-off"):
        passenger.leave(0)
    passenger.assign(0)
    with pytest.raises(RuntimeError, match="before boarding"):
        passenger.board(1)
    passenger.board(2)
    with pytest.raises(RuntimeError, match="before boarding"):
        passenger.board(2)
    passenger.leave(4)
    with pytest.raises(RuntimeError, match="before drop-off"):
        passenger.leave(4)
