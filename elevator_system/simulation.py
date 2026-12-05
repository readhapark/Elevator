"""Discrete-time engine and the public simulate function."""

from collections import deque
from collections.abc import Collection, Iterable, Mapping, Sequence

from .analytics import Journey, SimulationResult, summarize
from .config import SimulationConfig, integer
from .models import Elevator, Event, Passenger, PassengerID, Request
from .schedulers import Dispatcher

RequestInput = Request | Mapping[str, object]


def validate_requests(
    requests: Iterable[RequestInput], config: SimulationConfig, elevators: list[Elevator]
) -> list[Request]:
    if not isinstance(requests, Iterable) or isinstance(requests, str | bytes | Mapping):
        raise ValueError("requests must be an iterable of Request objects or mappings")
    validated = []
    seen: set[PassengerID] = set()
    for index, item in enumerate(requests):
        if isinstance(item, Request):
            request = item
        elif isinstance(item, Mapping):
            try:
                request = Request(**item)
            except TypeError as error:
                raise ValueError(f"request {index}: {error}") from error
        else:
            raise ValueError(f"request {index} must be a Request or mapping")
        identifier = request.passenger_id
        if type(identifier) not in (int, str) or identifier == "":
            raise ValueError(f"request {index}: passenger_id must be an integer or nonempty string")
        if identifier in seen:
            raise ValueError(f"duplicate passenger ID {identifier!r}")
        seen.add(identifier)
        integer(request.time, f"request {index} time")
        config.floor(request.source_floor, f"request {index} source_floor")
        config.floor(request.destination_floor, f"request {index} destination_floor")
        if request.source_floor == request.destination_floor:
            raise ValueError(f"request {index}: source and destination must differ")
        if not any(car.can_serve(request) for car in elevators):
            raise ValueError(f"request {index}: no elevator can serve both endpoints")
        validated.append(request)
    return sorted(validated, key=lambda request: request.time)


class Simulation:
    """Own the arrival queue, state transitions and clock."""

    def __init__(self, requests: Iterable[RequestInput], config: SimulationConfig) -> None:
        self.config = config
        self.elevators = [
            Elevator(
                index,
                floor,
                config.max_passengers,
                config.express_stops.get(index),
                config.travel_time_per_floor,
                config.door_duration,
            )
            for index, floor in enumerate(config.initial_positions or ())
        ]
        self.future = deque(validate_requests(requests, config, self.elevators))
        last_arrival = self.future[-1].time if self.future else 0
        max_leg = (config.num_floors - 1) * config.travel_time_per_floor
        self.deadline = last_arrival + (2 * len(self.future) + 1) * (max_leg + config.door_duration)
        self.pending: dict[PassengerID, Passenger] = {}
        self.arrived: dict[PassengerID, Passenger] = {}
        self.dispatcher = Dispatcher(config)
        self.positions: list[dict[str, int]] = []
        self.events: list[Event] = []
        self.journeys: list[Journey] = []
        self.waiting = 0
        self.peak_waiting = 0

    def tick(self, time: int) -> None:
        while self.future and self.future[0].time == time:
            request = self.future.popleft()
            passenger = Passenger(request)
            self.pending[request.passenger_id] = self.arrived[request.passenger_id] = passenger
            self.waiting += 1
        self.peak_waiting = max(self.peak_waiting, self.waiting)

        for car in self.elevators:
            for identifier in car.drop_off():
                passenger = self.arrived.pop(identifier)
                passenger.leave(time)
                self.journeys.append(Journey.from_passenger(passenger))
                self.events.append(
                    Event(time, "dropoff", car.elevator_id, car.floor, identifier, len(car.onboard))
                )

        for passenger in self.dispatcher.dispatch(self.pending, self.elevators, time):
            car = self.elevators[passenger.elevator_id]
            self.events.append(
                Event(
                    time,
                    "assigned",
                    car.elevator_id,
                    car.floor,
                    passenger.request.passenger_id,
                    len(car.onboard),
                )
            )

        for car in self.elevators:
            at_stop = car.at_stop
            for identifier in car.board():
                self.arrived[identifier].board(time)
                self.waiting -= 1
                self.events.append(
                    Event(time, "pickup", car.elevator_id, car.floor, identifier, len(car.onboard))
                )
            if at_stop:
                self.events.append(
                    Event(time, "stop", car.elevator_id, car.floor, load=len(car.onboard))
                )

        self.positions.append(
            {
                "time": time,
                **{f"elevator_{car.elevator_id}": car.floor for car in self.elevators},
            }
        )

    def run(self) -> SimulationResult:
        time = 0
        while True:
            self.tick(time)
            if not self.future and not self.arrived:
                break
            if time >= self.deadline or (
                self.arrived
                and not any(
                    car.route or car.door_left or car.next_floor is not None
                    for car in self.elevators
                )
            ):
                raise RuntimeError(
                    f"simulation stalled at t={time}; pending={list(self.pending)}, "
                    f"active={list(self.arrived)}"
                )
            for car in self.elevators:
                car.advance()
            time += 1
        summary = summarize(
            self.journeys,
            self.elevators,
            time,
            self.peak_waiting,
            self.config.wait_thresholds,
        )
        return SimulationResult(self.positions, self.journeys, summary, self.events)


def simulate(
    requests: Iterable[RequestInput],
    num_elevators: int = 1,
    num_floors: int = 10,
    max_passengers: int = 4,
    algorithm: str = "nearest_car",
    *,
    initial_positions: Sequence[int] | None = None,
    travel_time_per_floor: int = 1,
    door_duration: int = 0,
    express_stops: Mapping[int, Collection[int]] | None = None,
    zones: Mapping[int, Collection[int]] | None = None,
    fairness: str = "fifo",
    aging_weight: float = 1.0,
    starvation_threshold: int | None = None,
    wait_thresholds: Collection[int] = (10, 30, 60),
) -> SimulationResult:
    """Validate requests and run a deterministic online simulation through the final drop-off."""
    config = SimulationConfig(
        num_elevators=num_elevators,
        num_floors=num_floors,
        max_passengers=max_passengers,
        algorithm=algorithm,
        initial_positions=initial_positions,
        travel_time_per_floor=travel_time_per_floor,
        door_duration=door_duration,
        express_stops={} if express_stops is None else express_stops,
        zones={} if zones is None else zones,
        fairness=fairness,
        aging_weight=aging_weight,
        starvation_threshold=starvation_threshold,
        wait_thresholds=wait_thresholds,
    )
    return Simulation(requests, config).run()
