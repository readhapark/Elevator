"""Run a simple three-passenger simulation and write positions and journey artifacts."""

from elevator_system import Request, simulate

if __name__ == "__main__":
    requests = [Request(0, "P1", 0, 5), Request(2, "P2", 3, 8), Request(4, "P3", 7, 0)]
    result = simulate(requests, num_elevators=3)
    result.export("output/basic", include_events=True)
    print(result.summary["wait_time"])
