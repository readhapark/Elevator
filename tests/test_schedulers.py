import pytest

from elevator_system import Request, schedulers, simulate
from elevator_system.config import ALGORITHMS, FAIRNESS_POLICIES


def assigned(result):
    return [
        (event.passenger_id, event.elevator_id, event.time)
        for event in result.events
        if event.kind == "assigned"
    ]


def test_round_robin_rotation():
    result = simulate([Request(0, i, 0, 1) for i in range(5)], 3, 2, 2, "round_robin")
    assert [car for _, car, _ in assigned(result)] == [0, 1, 2, 0, 1]


def test_nearest_car_uses_eta_on_route_and_deterministic_ties():
    requests = [Request(0, "outbound", 0, 9), Request(2, "return", 2, 0)]
    result = simulate(requests, 2, initial_positions=(0, 5))
    assert assigned(result) == [("outbound", 0, 0), ("return", 1, 2)]
    result = simulate([Request(0, "tie", 2, 4)], 2, initial_positions=(1, 1))
    assert assigned(result) == [("tie", 0, 0)]


def test_nearest_car_prefers_zero_added_distance_on_eta_tie():
    result = simulate(
        [Request(0, "outbound", 0, 5), Request(1, "shared", 1, 4)],
        2,
        initial_positions=(1, 0),
    )
    assert assigned(result) == [("outbound", 1, 0), ("shared", 1, 1)]


def test_earliest_dropoff_accepts_longer_wait_for_a_shorter_total_journey():
    requests = [Request(0, "first", 6, 8), Request(0, "second", 2, 8)]
    options = dict(num_elevators=2, initial_positions=(1, 0), max_passengers=2, door_duration=2)
    nearest = simulate(requests, algorithm="nearest_car", **options)
    earliest = simulate(requests, algorithm="earliest_dropoff", **options)
    nearest_journey = next(j for j in nearest.passengers if j.passenger_id == "second")
    earliest_journey = next(j for j in earliest.passengers if j.passenger_id == "second")
    assert (nearest_journey.elevator_id, nearest_journey.wait_time, nearest_journey.total_time) == (
        0,
        1,
        11,
    )
    assert (
        earliest_journey.elevator_id,
        earliest_journey.wait_time,
        earliest_journey.total_time,
    ) == (1, 2, 10)


def test_min_total_journey_avoids_delaying_an_existing_passenger():
    requests = [Request(0, "existing", 0, 8), Request(1, "new", 2, 3)]
    options = dict(num_elevators=2, initial_positions=(0, 7), door_duration=2)
    earliest = simulate(requests, algorithm="earliest_dropoff", **options)
    combined = simulate(requests, algorithm="min_total_journey", **options)

    assert simulate(requests, **options) == combined
    assert assigned(earliest) == [("existing", 0, 0), ("new", 0, 1)]
    assert assigned(combined) == [("existing", 0, 0), ("new", 1, 1)]
    assert {j.passenger_id: j.total_time for j in earliest.passengers} == {"new": 6, "existing": 14}
    assert {j.passenger_id: j.total_time for j in combined.passengers} == {"new": 8, "existing": 10}


@pytest.mark.parametrize("fairness", FAIRNESS_POLICIES)
def test_min_total_journey_matches_nearest_car_in_zero_door_example(fairness):
    requests = [Request(0, "existing", 0, 8), Request(1, "new", 2, 3)]
    options = dict(num_elevators=2, initial_positions=(0, 7), door_duration=0, fairness=fairness)
    nearest = simulate(requests, algorithm="nearest_car", **options)
    earliest = simulate(requests, algorithm="earliest_dropoff", **options)
    combined = simulate(requests, algorithm="min_total_journey", **options)

    assert combined == earliest == nearest
    assert assigned(combined) == [("existing", 0, 0), ("new", 0, 1)]
    assert {j.passenger_id: j.total_time for j in combined.passengers} == {"new": 2, "existing": 8}


def test_min_total_journey_can_choose_a_later_pickup_on_the_same_car():
    requests = [Request(0, rider, 0, 8) for rider in range(4)] + [Request(1, "new", 2, 3)]
    options = dict(max_passengers=5, door_duration=2)
    earliest = simulate(requests, algorithm="earliest_dropoff", **options)
    combined = simulate(requests, algorithm="min_total_journey", **options)

    assert assigned(combined)[-1] == ("new", 0, 1)
    assert sum(j.total_time for j in earliest.passengers) == 62
    assert sum(j.total_time for j in combined.passengers) == 60
    assert combined.summary["peak_occupancy"] == 4


def test_zone_preference_then_fallback_for_cross_zone_requests():
    result = simulate(
        [Request(0, "first", 0, 8), Request(0, "second", 0, 7)],
        2,
        10,
        1,
        "zone_based",
        initial_positions=(0, 5),
        zones={0: {1}, 1: {0}},
        express_stops={1: {0, 8}},
    )
    assert assigned(result) == [("first", 1, 0), ("second", 0, 0)]
    default = simulate([Request(0, "upper", 8, 0)], 2, 10, 1, "zone_based")
    assert assigned(default) == [("upper", 1, 0)]


@pytest.mark.parametrize("algorithm", ALGORITHMS)
def test_express_passes_unsupported_floors_with_no_service(algorithm):
    result = simulate(
        [Request(0, "a", 0, 5)],
        num_floors=6,
        algorithm=algorithm,
        express_stops={0: {0, 5}},
    )
    assert [event.floor for event in result.events if event.kind == "stop"] == [0, 5]
    assert [row["elevator_0"] for row in result.positions] == [0, 1, 2, 3, 4, 5]


@pytest.mark.parametrize("algorithm", ALGORITHMS)
@pytest.mark.parametrize(("source", "destination"), [(0, 2), (2, 5), (1, 2)])
def test_unsupported_express_endpoints(algorithm, source, destination):
    with pytest.raises(ValueError, match="no elevator can serve"):
        simulate(
            [Request(0, 1, source, destination)], algorithm=algorithm, express_stops={0: {0, 5}}
        )
    result = simulate(
        [Request(0, 1, source, destination)], 2, algorithm=algorithm, express_stops={0: {0, 5}}
    )
    assert assigned(result) == [(1, 1, 0)]


def test_shared_stop_unloads_before_boarding():
    result = simulate(
        [Request(0, "a", 0, 3), Request(0, "b", 0, 3), Request(0, "c", 3, 0)], max_passengers=2
    )
    assert assigned(result) == [("a", 0, 0), ("b", 0, 0), ("c", 0, 0)]
    assert [(event.kind, event.passenger_id) for event in result.events if event.time == 3] == [
        ("dropoff", "a"),
        ("dropoff", "b"),
        ("pickup", "c"),
        ("stop", None),
    ]
    assert result.summary["peak_occupancy"] == 2
    assert result.summary["peak_waiting_queue"] == 3
    assert result.summary["direction_changes"] == 1


def test_full_car_reserves_on_route_pickup_with_destination_beyond_last_stop():
    result = simulate(
        [Request(0, "a", 0, 3), Request(0, "b", 0, 3), Request(1, "c", 3, 6)],
        max_passengers=2,
    )
    reservation = next(
        event for event in result.events if event.kind == "assigned" and event.passenger_id == "c"
    )
    assert (reservation.time, reservation.load) == (1, 2)
    assert [(event.kind, event.passenger_id) for event in result.events if event.time == 3] == [
        ("dropoff", "a"),
        ("dropoff", "b"),
        ("pickup", "c"),
        ("stop", None),
    ]
    assert result.summary["peak_occupancy"] == 2
    assert result.summary["total_floors_travelled"] == 6


def test_route_reserves_space_after_intermediate_dropoff():
    result = simulate(
        [Request(0, "a", 0, 3), Request(0, "b", 0, 8), Request(1, "c", 3, 6)], max_passengers=2
    )
    assert assigned(result) == [("a", 0, 0), ("b", 0, 0), ("c", 0, 1)]
    assert result.summary["total_floors_travelled"] == 8
    by_id = {journey.passenger_id: journey for journey in result.passengers}
    assert by_id["a"].dropoff_time == by_id["c"].pickup_time


def test_full_car_reserves_off_route_pickup_after_existing_trip():
    result = simulate(
        [Request(0, "a", 0, 5), Request(1, "b", 2, 4)],
        max_passengers=1,
    )
    assert assigned(result) == [("a", 0, 0), ("b", 0, 1)]
    assert [(j.passenger_id, j.pickup_time, j.dropoff_time) for j in result.passengers] == [
        ("a", 0, 5),
        ("b", 8, 10),
    ]
    assert result.summary["peak_occupancy"] == 1


@pytest.mark.parametrize(
    ("fairness", "expected"),
    [
        ("fifo", "first"),
        ("efficiency", "closer"),
    ],
)
def test_fairness_orders_simultaneous_requests(fairness, expected):
    result = simulate(
        [Request(0, "first", 5, 6), Request(0, "closer", 0, 1)],
        max_passengers=1,
        fairness=fairness,
    )
    assert assigned(result)[0] == (expected, 0, 0)
    assert all(tick == 0 for _, _, tick in assigned(result))


def test_efficiency_refreshes_only_changed_car_offers_within_a_tick(monkeypatch):
    calls = []
    propose = schedulers.propose

    def track_offer(car, request, **options):
        calls.append((request.id, car.elevator_id, car.floor))
        return propose(car, request, **options)

    monkeypatch.setattr(schedulers, "propose", track_offer)
    requests = [
        Request(0, "a", 0, 2),
        Request(0, "b", 0, 2),
        Request(0, "c", 0, 2),
        Request(1, "later", 1, 2),
    ]
    result = simulate(requests, num_elevators=2, max_passengers=1, fairness="efficiency")
    assert assigned(result)[:3] == [("a", 0, 0), ("b", 1, 0), ("c", 0, 0)]
    assert calls == [
        ("a", 0, 0),
        ("a", 1, 0),
        ("b", 0, 0),
        ("b", 1, 0),
        ("c", 0, 0),
        ("c", 1, 0),
        ("b", 0, 0),
        ("c", 0, 0),
        ("c", 1, 0),
        ("later", 0, 1),
        ("later", 1, 1),
    ]
