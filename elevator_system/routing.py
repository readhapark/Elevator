"""Capacity-checked route proposals that preserve the existing stop order."""

from collections.abc import Iterator
from dataclasses import dataclass

from .models import Elevator, Request, Stop


@dataclass(frozen=True, slots=True)
class Plan:
    route: tuple[Stop, ...]
    pickup_eta: int
    added_distance: int


def insert_stop(route: tuple[Stop, ...], index: int, stop: Stop) -> tuple[Stop, ...]:
    """Coalesce consecutive visits so unloading precedes boarding at each stop."""
    if index and route[index - 1].floor == stop.floor:
        index -= 1
    if index < len(route) and route[index].floor == stop.floor:
        existing = route[index]
        merged = Stop(
            stop.floor, existing.pickups + stop.pickups, existing.dropoffs + stop.dropoffs
        )
        return (*route[:index], merged, *route[index + 1 :])
    return (*route[:index], stop, *route[index:])


def on_path(route: tuple[Stop, ...], origin: int, floor: int) -> Iterator[int]:
    """Yield insertion indices for visits that add no travel distance."""
    previous = origin
    for index, stop in enumerate(route):
        if min(previous, stop.floor) <= floor <= max(previous, stop.floor):
            yield index
        previous = stop.floor


def distance(origin: int, route: tuple[Stop, ...]) -> int:
    floors = (origin, *(stop.floor for stop in route))
    return sum(abs(right - left) for left, right in zip(floors, floors[1:], strict=False))


def evaluate(
    elevator: Elevator, request: Request, route: tuple[Stop, ...], origin: int, base_distance: int
) -> Plan | None:
    load = len(elevator.onboard)
    time = elevator.door_left + elevator.travel_left
    previous = origin
    pickup_eta = 0
    for stop in route:
        time += abs(stop.floor - previous) * elevator.travel_time
        load += len(stop.pickups) - len(stop.dropoffs)
        if not 0 <= load <= elevator.capacity:
            return None
        if request.passenger_id in stop.pickups:
            pickup_eta = time
        time += elevator.door_duration
        previous = stop.floor
    return Plan(route, pickup_eta, distance(origin, route) - base_distance)


def propose(elevator: Elevator, request: Request) -> Plan | None:
    """Try compatible insertions and append when a conservative reservation fits."""
    if not elevator.can_serve(request):
        return None
    origin = elevator.floor if elevator.next_floor is None else elevator.next_floor
    route = elevator.route
    pickup = Stop(request.source_floor, pickups=(request.passenger_id,))
    dropoff = Stop(request.destination_floor, dropoffs=(request.passenger_id,))
    base_distance = distance(origin, route)
    outstanding = len(elevator.onboard) + sum(len(stop.pickups) for stop in route)
    can_extend = outstanding < elevator.capacity
    candidates = set()
    for pickup_index in on_path(route, origin, pickup.floor):
        with_pickup = insert_stop(route, pickup_index, pickup)
        actual = next(
            i for i, stop in enumerate(with_pickup) if request.passenger_id in stop.pickups
        )
        # A shared journey follows a single directional sweep between its endpoints.
        sign = 1 if dropoff.floor > pickup.floor else -1
        previous = pickup.floor
        for index in range(actual + 1, len(with_pickup)):
            floor = with_pickup[index].floor
            if sign * (floor - previous) < 0:
                break
            if sign * (dropoff.floor - floor) <= 0:
                candidates.add(insert_stop(with_pickup, index, dropoff))
                break
            previous = floor
        else:
            if can_extend:
                candidates.add((*with_pickup, dropoff))

    if can_extend:
        appended = insert_stop(route, len(route), pickup)
        candidates.add((*appended, dropoff))
    plans = (
        plan
        for candidate in candidates
        if (plan := evaluate(elevator, request, candidate, origin, base_distance)) is not None
    )
    # Floor sequences settle equivalent route proposals without comparing mixed ID types.
    return min(
        plans,
        key=lambda plan: (
            plan.pickup_eta,
            plan.added_distance,
            tuple(stop.floor for stop in plan.route),
            tuple(i for i, stop in enumerate(plan.route) if request.passenger_id in stop.pickups),
            tuple(i for i, stop in enumerate(plan.route) if request.passenger_id in stop.dropoffs),
        ),
        default=None,
    )
