"""Passenger lifecycle, elevator state and timestamped domain events."""

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum

PassengerID = str | int


@dataclass(frozen=True, slots=True)
class Request:
    time: int
    passenger_id: PassengerID
    source_floor: int
    destination_floor: int


class Status(StrEnum):
    WAITING = "waiting"
    ASSIGNED = "assigned"
    ONBOARD = "onboard"
    COMPLETED = "completed"


class Direction(IntEnum):
    DOWN = -1
    IDLE = 0
    UP = 1


class ElevatorState(StrEnum):
    IDLE = "idle"
    MOVING = "moving"
    DOOR_OPEN = "door_open"


@dataclass(slots=True)
class Passenger:
    request: Request
    status: Status = Status.WAITING
    elevator_id: int | None = None
    pickup_time: int | None = None
    dropoff_time: int | None = None

    def assign(self, elevator_id: int) -> None:
        if self.status is not Status.WAITING:
            raise RuntimeError("passenger must be waiting before assignment")
        self.elevator_id = elevator_id
        self.status = Status.ASSIGNED

    def board(self, time: int) -> None:
        if self.status is not Status.ASSIGNED or time < self.request.time:
            raise RuntimeError("passenger must be assigned and present before boarding")
        self.pickup_time = time
        self.status = Status.ONBOARD

    def leave(self, time: int) -> None:
        if self.status is not Status.ONBOARD:
            raise RuntimeError("passenger must be onboard before drop-off")
        self.dropoff_time = time
        self.status = Status.COMPLETED


@dataclass(frozen=True, slots=True)
class Stop:
    floor: int
    pickups: tuple[PassengerID, ...] = ()
    dropoffs: tuple[PassengerID, ...] = ()


@dataclass(frozen=True, slots=True)
class Event:
    time: int
    kind: str
    elevator_id: int
    floor: int
    passenger_id: PassengerID | None = None
    load: int = 0


@dataclass(slots=True)
class Elevator:
    elevator_id: int
    floor: int
    capacity: int
    permitted_floors: frozenset[int] | None
    travel_time: int
    door_duration: int
    route: tuple[Stop, ...] = ()
    onboard: set[PassengerID] = field(default_factory=set)
    direction: Direction = Direction.IDLE
    state: ElevatorState = ElevatorState.IDLE
    last_direction: Direction = Direction.IDLE
    next_floor: int | None = None
    travel_left: int = 0
    door_left: int = 0
    distance: int = 0
    busy_time: int = 0
    idle_time: int = 0
    seat_ticks: int = 0
    peak_load: int = 0
    stops: int = 0
    reversals: int = 0

    def can_serve(self, request: Request) -> bool:
        floors = self.permitted_floors
        return floors is None or {request.source_floor, request.destination_floor} <= floors

    @property
    def available_capacity(self) -> int:
        return self.capacity - len(self.onboard)

    @property
    def at_stop(self) -> bool:
        return (
            self.next_floor is None
            and self.door_left == 0
            and bool(self.route)
            and self.route[0].floor == self.floor
        )

    def drop_off(self) -> tuple[PassengerID, ...]:
        if not self.at_stop:
            return ()
        stop = self.route[0]
        self.onboard.difference_update(stop.dropoffs)
        self.route = (Stop(stop.floor, stop.pickups), *self.route[1:])
        return stop.dropoffs

    def board(self) -> tuple[PassengerID, ...]:
        if not self.at_stop:
            return ()
        stop, *remaining = self.route
        if len(stop.pickups) > self.available_capacity:
            raise RuntimeError(
                f"route over capacity at elevator {self.elevator_id}, floor {self.floor}"
            )
        self.onboard.update(stop.pickups)
        self.peak_load = max(self.peak_load, len(self.onboard))
        self.route = tuple(remaining)
        self.door_left = self.door_duration
        self.state = ElevatorState.DOOR_OPEN
        self.stops += 1
        return stop.pickups

    def advance(self) -> None:
        """Account for and advance one interval, completing any floor crossing."""
        self.seat_ticks += len(self.onboard)
        if self.door_left:
            self.state = ElevatorState.DOOR_OPEN
            self.busy_time += 1
            self.door_left -= 1
            return
        if self.next_floor is None and self.route:
            self.direction = Direction.UP if self.route[0].floor > self.floor else Direction.DOWN
            if self.last_direction not in (Direction.IDLE, self.direction):
                self.reversals += 1
            self.last_direction = self.direction
            self.next_floor = self.floor + self.direction
            self.travel_left = self.travel_time
        if self.next_floor is None:
            self.state = ElevatorState.IDLE
            self.direction = Direction.IDLE
            self.idle_time += 1
            return
        self.state = ElevatorState.MOVING
        self.busy_time += 1
        self.travel_left -= 1
        if self.travel_left == 0:
            self.floor = self.next_floor
            self.next_floor = None
            self.distance += 1
