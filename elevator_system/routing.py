"""Capacity-checked route proposals that preserve the existing stop order."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from .models import Elevator, Request, Stop

RouteObjective = Literal["pickup", "dropoff", "total_journey"]


@dataclass(frozen=True, slots=True)
class Plan:
    route: tuple[Stop, ...]
    pickup_eta: int
    dropoff_eta: int
    added_distance: int
    added_journey_time: int | None = None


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


def scheduled_dropoff_total(elevator: Elevator, origin: int) -> int:
    """Sum the remaining journey times of everyone already on the route."""
    elapsed = elevator.door_left + elevator.travel_left
    total = 0
    previous = origin
    for stop in elevator.route:
        elapsed += abs(stop.floor - previous) * elevator.travel_time
        total += elapsed * len(stop.dropoffs)
        elapsed += elevator.door_duration
        previous = stop.floor
    return total


def evaluate(
    elevator: Elevator,
    request: Request,
    route: tuple[Stop, ...],
    origin: int,
    base_distance: int,
    baseline_dropoff_total: int | None,
) -> Plan | None:
    load = len(elevator.onboard)
    time = elevator.door_left + elevator.travel_left
    previous = origin
    pickup_eta = 0
    dropoff_eta = 0
    travelled = 0
    # Candidate drop-offs include the new passenger and everyone already assigned.
    added_journey_time = None if baseline_dropoff_total is None else -baseline_dropoff_total
    for stop in route:
        leg = abs(stop.floor - previous)
        travelled += leg
        time += leg * elevator.travel_time
        load += len(stop.pickups) - len(stop.dropoffs)
        if not 0 <= load <= elevator.capacity:
            return None
        if request.id in stop.pickups:
            pickup_eta = time
        if request.id in stop.dropoffs:
            dropoff_eta = time
        if added_journey_time is not None:
            added_journey_time += time * len(stop.dropoffs)
        time += elevator.door_duration
        previous = stop.floor
    return Plan(route, pickup_eta, dropoff_eta, travelled - base_distance, added_journey_time)


def propose(
    elevator: Elevator, request: Request, *, objective: RouteObjective = "pickup"
) -> Plan | None:
    """Offer on-route pickups or a trip after the current route."""
    if not elevator.can_serve(request):
        return None
    origin = elevator.floor if elevator.next_floor is None else elevator.next_floor
    route = elevator.route
    pickup = Stop(request.source, pickups=(request.id,))
    dropoff = Stop(request.dest, dropoffs=(request.id,))
    base_distance = distance(origin, route)
    baseline = scheduled_dropoff_total(elevator, origin) if objective == "total_journey" else None
    candidates = set()
    for pickup_index in on_path(route, origin, pickup.floor):
        with_pickup = insert_stop(route, pickup_index, pickup)
        actual = next(i for i, stop in enumerate(with_pickup) if request.id in stop.pickups)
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
            candidates.add((*with_pickup, dropoff))

    appended = insert_stop(route, len(route), pickup)
    candidates.add((*appended, dropoff))
    plans = (
        plan
        for candidate in candidates
        if (plan := evaluate(elevator, request, candidate, origin, base_distance, baseline))
        is not None
    )

    def primary_cost(plan: Plan) -> int:
        if plan.added_journey_time is not None:
            return plan.added_journey_time
        return plan.dropoff_eta if objective == "dropoff" else plan.pickup_eta

    # Floor sequences settle equivalent route proposals without comparing mixed ID types.
    return min(
        plans,
        key=lambda plan: (
            primary_cost(plan),
            plan.pickup_eta,
            plan.added_distance,
            tuple(stop.floor for stop in plan.route),
            tuple(i for i, stop in enumerate(plan.route) if request.id in stop.pickups),
            tuple(i for i, stop in enumerate(plan.route) if request.id in stop.dropoffs),
        ),
        default=None,
    )
