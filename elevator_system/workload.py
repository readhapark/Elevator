"""Seeded synthetic workloads with independent arrival and journey randomness."""

from math import isfinite
from random import Random

from .config import integer
from .models import Request

TRAFFIC = ("morning_rush", "evening_rush", "uniform", "mixed", "burst", "high_demand", "skewed")


def generate_requests(
    num_passengers: int = 100,
    num_floors: int = 20,
    *,
    arrival_rate: float = 1.0,
    arrival_duration: int | None = None,
    traffic: str = "uniform",
    seed: int = 42,
) -> list[Request]:
    """Sample exponential interarrivals and optionally cap arrival ticks at a horizon."""
    integer(num_passengers, "num_passengers")
    integer(num_floors, "num_floors", 2 if num_passengers else 1)
    try:
        rate = float(arrival_rate) if type(arrival_rate) in (int, float) else 0.0
    except OverflowError:
        rate = float("inf")
    if not isfinite(rate) or rate <= 0:
        raise ValueError("arrival_rate must be finite and positive")
    if arrival_duration is not None:
        integer(arrival_duration, "arrival_duration", 1)
    if traffic not in TRAFFIC:
        raise ValueError(f"unknown traffic {traffic!r}; choose from {TRAFFIC}")
    if type(seed) is not int:
        raise ValueError("seed must be an integer")

    arrivals, journeys = Random(seed), Random(seed ^ 0x9E3779B9)
    floors = range(num_floors)
    popular = sorted({0, num_floors // 2, num_floors - 1})
    clock = 0.0
    requests = []
    for index in range(num_passengers):
        if traffic != "burst":
            gap = arrivals.expovariate(rate)
            clock += gap / 5 if traffic == "high_demand" else gap
            if arrival_duration is not None:
                clock = min(clock, arrival_duration - 1)
            if not isfinite(clock):
                raise ValueError("arrival_rate is too small to represent arrival timestamps")
        share = journeys.random()
        if traffic == "morning_rush" and share < 0.85:
            source, destination = 0, journeys.randrange(1, num_floors)
        elif traffic == "evening_rush" and share < 0.85:
            source, destination = journeys.randrange(1, num_floors), 0
        elif traffic == "mixed" and share < 0.5:
            other = journeys.randrange(1, num_floors)
            source, destination = (0, other) if share < 0.25 else (other, 0)
        else:
            population = popular if traffic == "skewed" and share < 0.85 else floors
            source, destination = journeys.sample(population, 2)
        requests.append(Request(int(clock), f"P{index + 1}", source, destination))
    return requests
