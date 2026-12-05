"""Elevator selection strategies and an independent request-priority policy."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from .config import SimulationConfig
from .models import Elevator, Passenger, PassengerID
from .routing import Plan, propose


@dataclass(frozen=True, slots=True)
class Offer:
    elevator_id: int
    plan: Plan


class Scheduler(ABC):
    """Choose from eligible offers built for one arrived request."""

    @abstractmethod
    def select(self, passenger: Passenger, offers: Sequence[Offer]) -> Offer:
        """Choose an elevator without changing state."""

    def assigned(self, elevator_id: int) -> None:
        """Update strategy state after an assignment is committed."""
        return None


def nearest(offer: Offer) -> tuple[int, int, int]:
    return offer.plan.pickup_eta, offer.plan.added_distance, offer.elevator_id


class NearestCar(Scheduler):
    def select(self, passenger: Passenger, offers: Sequence[Offer]) -> Offer:
        return min(offers, key=nearest)


class RoundRobin(Scheduler):
    def __init__(self, size: int) -> None:
        self.size = size
        self.index = 0

    def select(self, passenger: Passenger, offers: Sequence[Offer]) -> Offer:
        return min(offers, key=lambda offer: (offer.elevator_id - self.index) % self.size)

    def assigned(self, elevator_id: int) -> None:
        self.index = (elevator_id + 1) % self.size


class ZoneBased(Scheduler):
    def __init__(self, config: SimulationConfig) -> None:
        self.zones = config.zones
        self.size = config.num_elevators
        self.floors = config.num_floors

    def select(self, passenger: Passenger, offers: Sequence[Offer]) -> Offer:
        floor = passenger.request.source_floor
        default_owner = floor * self.size // self.floors

        def rank(offer: Offer) -> tuple[bool, int, int, int]:
            zone = self.zones.get(offer.elevator_id)
            preferred = floor in zone if zone is not None else offer.elevator_id == default_owner
            return (not preferred, *nearest(offer))

        return min(offers, key=rank)


class Dispatcher:
    """Accepts only arrived, unassigned passengers and current elevator state."""

    def __init__(self, config: SimulationConfig) -> None:
        self.policy = config.fairness
        self.weight = Fraction(config.aging_weight)
        self.threshold = config.starvation_threshold
        self.scheduler = {
            "nearest_car": lambda: NearestCar(),
            "round_robin": lambda: RoundRobin(config.num_elevators),
            "zone_based": lambda: ZoneBased(config),
        }[config.algorithm]()

    def priority(self, passenger: Passenger, eta: int, time: int) -> tuple[int, int | Fraction]:
        age = time - passenger.request.time
        if self.threshold is not None and age >= self.threshold:
            return 0, -age
        if self.policy == "fifo":
            return 1, -age
        if self.policy == "efficiency":
            return 1, eta
        return 1, eta - self.weight * age

    def dispatch(
        self, pending: dict[PassengerID, Passenger], elevators: Sequence[Elevator], time: int
    ) -> list[Passenger]:
        assigned = []
        while pending:
            best = None
            for passenger in pending.values():
                offers = [
                    Offer(car.elevator_id, plan)
                    for car in elevators
                    if (plan := propose(car, passenger.request)) is not None
                ]
                if not offers:
                    continue
                eta = min(offer.plan.pickup_eta for offer in offers)
                rank = self.priority(passenger, eta, time)
                if best is None or rank < best[0]:
                    best = rank, passenger, offers
                # Arrival order already applies FIFO and its starvation promotion.
                if self.policy == "fifo":
                    break
            if best is None:
                break
            _, passenger, offers = best
            selection = self.scheduler.select(passenger, offers)
            passenger.assign(selection.elevator_id)
            elevators[selection.elevator_id].route = selection.plan.route
            self.scheduler.assigned(selection.elevator_id)
            del pending[passenger.request.passenger_id]
            assigned.append(passenger)
        return assigned
