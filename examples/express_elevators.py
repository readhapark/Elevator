"""Show a standard elevator and an express elevator sharing service."""

from elevator_system import Request, simulate

if __name__ == "__main__":
    requests = [Request(0, "express", 0, 10), Request(0, "local", 2, 6)]
    result = simulate(
        requests,
        num_elevators=2,
        num_floors=11,
        initial_positions=(2, 0),
        express_stops={1: {0, 5, 10}},
    )
    result.export("output/express", include_events=True)
    print([(journey.passenger_id, journey.elevator_id) for journey in result.passengers])
