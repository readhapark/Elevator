"""Elevator selection strategies and an independent request-priority policy."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass

from .config import SimulationConfig
from .models import Elevator, Passenger, PassengerID
from .routing import Plan, RouteObjective, propose


@dataclass(frozen=True, slots=True)
class Offer:
    elevator_id: int
    plan: Plan


class Scheduler(ABC):
    """Choose from eligible offers built for one arrived request."""

    objective: RouteObjective = "pickup"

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


class EarliestDropoff(Scheduler):
    objective: RouteObjective = "dropoff"

    def select(self, passenger: Passenger, offers: Sequence[Offer]) -> Offer:
        return min(offers, key=lambda offer: (offer.plan.dropoff_eta, *nearest(offer)))


class MinTotalJourney(Scheduler):
    objective: RouteObjective = "total_journey"

    def select(self, passenger: Passenger, offers: Sequence[Offer]) -> Offer:
        def rank(offer: Offer) -> tuple[int, int, int, int]:
            cost = offer.plan.added_journey_time
            assert cost is not None
            return cost, *nearest(offer)

        return min(offers, key=rank)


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
        floor = passenger.request.source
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
        self.scheduler = {
            "nearest_car": NearestCar,
            "earliest_dropoff": EarliestDropoff,
            "min_total_journey": MinTotalJourney,
            "round_robin": lambda: RoundRobin(config.num_elevators),
            "zone_based": lambda: ZoneBased(config),
        }[config.algorithm]()

    def _offer(self, car: Elevator, passenger: Passenger) -> Offer | None:
        plan = propose(car, passenger.request, objective=self.scheduler.objective)
        return Offer(car.elevator_id, plan) if plan is not None else None

    def dispatch(
        self, pending: dict[PassengerID, Passenger], elevators: Sequence[Elevator]
    ) -> list[Passenger]:
        assigned = []
        fifo = self.policy == "fifo"
        cached_offers: dict[PassengerID, list[Offer | None]] = {}
        changed_car: int | None = None
        while pending:
            best = None
            for request_id, passenger in pending.items():
                if fifo or changed_car is None:
                    candidates = [self._offer(car, passenger) for car in elevators]
                    if not fifo:
                        cached_offers[request_id] = candidates
                else:
                    # Within this dispatch pass, only the last selected car changed.
                    candidates = cached_offers[request_id]
                    candidates[changed_car] = self._offer(elevators[changed_car], passenger)
                offers = [offer for offer in candidates if offer is not None]
                if not offers:
                    raise RuntimeError(
                        f"no reservation available for validated request {passenger.request.id!r}"
                    )
                eta = 0 if fifo else min(offer.plan.pickup_eta for offer in offers)
                if best is None or eta < best[0]:
                    best = eta, passenger, offers
                if fifo:
                    break
            if best is None:
                break
            _, passenger, offers = best
            selection = self.scheduler.select(passenger, offers)
            passenger.assign(selection.elevator_id)
            elevators[selection.elevator_id].route = selection.plan.route
            self.scheduler.assigned(selection.elevator_id)
            if not fifo:
                changed_car = selection.elevator_id
                del cached_offers[passenger.request.id]
            del pending[passenger.request.id]
            assigned.append(passenger)
        return assigned
