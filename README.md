# Elevator

Elevator is a deterministic Python simulator for comparing online dispatch strategies in a multi-floor building. It models independent elevator movement, shared rides, capacity limits, express cars and queues, and reports both passenger experience and fleet performance.

## Install and run

Python 3.11 or later is required. The simulation core uses the standard library. Install the development and chart extras to run pytest, Ruff and Matplotlib.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,analytics]'

python main.py --elevators 3 --floors 20 --capacity 8 \
  --algorithm nearest_car --fairness aging --passengers 100 \
  --traffic morning_rush --seed 42 --events --charts --output output/morning

elevator-sim --help
```

Use `python -m pip install -e .` for the core and CLI without chart or test dependencies.

### Supply requests

CSV uses the header below. Passenger IDs in CSV are strings, including any leading zeros.

```csv
time,passenger_id,source_floor,destination_floor
0,P1,0,5
2,P2,3,8
4,P3,7,0
```

JSON accepts an array of objects with the same four fields. The Python API accepts mappings or immutable `Request` objects. JSON and Python IDs can be integers or nonempty strings. IDs must be unique, times must be nonnegative integers, and endpoints must be different and within the building. Input may be unsorted. Requests with equal timestamps retain input order.

```sh
python main.py --input requests.csv --elevators 5 --floors 20 --capacity 8 \
  --algorithm round_robin --output output/from-file
```

```python
from elevator_system import simulate

result = simulate(
    requests=[
        {"time": 0, "passenger_id": "P1", "source_floor": 0, "destination_floor": 5},
        {"time": 2, "passenger_id": "P2", "source_floor": 3, "destination_floor": 8},
        {"time": 4, "passenger_id": "P3", "source_floor": 7, "destination_floor": 0},
    ],
    num_elevators=3,
    num_floors=10,
    max_passengers=4,
    algorithm="nearest_car",
)
result.export("output/basic", include_events=True)
print(result.summary["wait_time"])
```

`result.to_dict()` provides plain records for JSON, CSV processing or `pandas.DataFrame`.

### Configuration

| API option | CLI flag | API default and meaning |
| --- | --- | --- |
| `num_elevators` | `--elevators` | 1 car. The CLI defaults to 3 |
| `num_floors` | `--floors` | 10 floors numbered from 0. The CLI defaults to 20 |
| `max_passengers` | `--capacity` | 4 seats per car |
| `algorithm` | `--algorithm` | `nearest_car`, `round_robin` or `zone_based` |
| `initial_positions` | `--initial-positions 0 5` | Floor 0 for standard cars, lowest permitted floor for each express car |
| `travel_time_per_floor` | `--travel-time` | 1 tick per floor crossing |
| `door_duration` | `--door-duration` | 0 ticks. Set a positive value to model optional door dwell |
| `express_stops` | `--express-stops '{"2":[0,5,10,15,19]}'` | All cars serve all floors unless restricted here |
| `zones` | `--zones '{"0":[0,1],"1":[2,3]}'` | Custom pickup preferences by car for `zone_based`. Omitted cars use automatic zones |
| `fairness` | `--fairness` | `fifo`, `efficiency` or `aging` |
| `aging_weight` | `--aging-weight` | 1.0 estimated pickup ticks per tick already waited |
| `starvation_threshold` | `--starvation-threshold` | Disabled by default. Promotes eligible requests once they reach the threshold |
| `wait_thresholds` | `--wait-thresholds 10 30 60` | Report the percentage of passengers waiting strictly longer than each threshold |

Express cars may traverse any floor at the usual speed. Passenger service requires permission at both endpoints. Initial positions can be at any valid floor, even when service is restricted there. Validation rejects requests with no eligible car. Journeys use a single car.

## Simulation model

Each tick starts at the last fully reached floor. The engine releases this tick's requests, unloads cars at service stops, dispatches arrived requests, boards assigned passengers, and records positions. Each car then advances through one door, movement or idle interval. With slow travel, the logged floor remains at the last reached floor until the crossing finishes. A floor crossing in progress commits the car to that adjacent floor. Pickup and drop-off happen within the current tick. By default a car can depart immediately after boarding or unloading and reach the next floor on the following tick. A positive door duration adds stationary ticks after each stop, including after boarding. The log includes one row for every tick from zero through the final drop-off, even when no car moves or no requests arrive.

```mermaid
sequenceDiagram
    participant A as Arrival queue
    participant E as Engine
    participant D as Dispatcher
    participant C as Elevator fleet
    A->>E: Requests with timestamp t
    E->>C: Unload cars at service stops
    E->>D: Arrived unassigned passengers and current cars
    D->>C: Commit eligible assignments
    E->>C: Board passengers
    E->>E: Log positions at t
    E->>C: Advance one interval if work remains
```

```mermaid
flowchart LR
    API["API and CLI"] --> Engine["Simulation engine"]
    Workload["Seeded generator"] --> Engine
    Engine --> Dispatcher["Dispatch and priority"]
    Dispatcher --> Routing["Route feasibility and pickup ETA"]
    Dispatcher --> Strategy["Round robin, nearest car or zones"]
    Engine --> Analytics["Journey records and metrics"]
    Analytics --> CSV["CSV, JSON and Matplotlib"]
```

```mermaid
stateDiagram-v2
    state "Passengers" as Passenger {
        [*] --> Waiting
        Waiting --> Assigned
        Assigned --> Onboard
        Onboard --> Completed
    }
    state "Elevators" as Car {
        [*] --> Idle
        Idle --> Moving
        Idle --> DoorOpen
        Moving --> DoorOpen
        DoorOpen --> Moving
        DoorOpen --> Idle
        DoorOpen --> DoorOpen: next stop at same floor
    }
```

The engine sorts and validates the input once, then retains future requests in its own deque. The dispatcher sees only arrived passengers and current elevator state. Strategy objects receive a single arrived passenger and the eligible route offers for that passenger. Tests vary future requests and compare the position and event prefixes for every scheduler and fairness policy. A progress guard checks for active passengers with no remaining car work and enforces a conservative completion bound derived from the maximum distance between stops and the number of passenger events.

### Scheduling and capacity

- **Round robin** rotates through eligible cars after each assignment and skips incompatible cars or cars without a feasible route.
- **Nearest car** uses the earliest predicted pickup, then added floor crossings, then car ID. ETA includes committed travel, queued stops and door intervals. Later requests can change the realised pickup time.
- **Zone based** prefers a designated car or group according to pickup floor and uses nearest-car scoring within each preference group. Automatic contiguous zones use `floor * num_elevators // num_floors`. Ineligible preferred cars are skipped. The destination can be outside the zone.

All strategies share a route planner. It tries pickup and drop-off insertions on an existing directional sweep. It may extend that sweep or append a new trip when there are fewer outstanding passengers than capacity. For an insertion, a passenger may reserve space freed by an earlier drop-off, even when all seats are currently reserved. Each proposal is checked from the current load through the full route, with drop-offs freeing space before pickups. Adjacent same-floor visits merge to allow shared boarding and unloading. Existing stop order is preserved. Conservative append reservations keep detours bounded, though a broader route search could find more feasible assignments.

### Fairness

FIFO gives the oldest eligible request precedence. Efficiency prioritises the best currently available pickup ETA across cars. Aging subtracts `aging_weight * elapsed_wait` from that ETA. The strategy then selects a car for the winning request, which may differ from the car with the best ETA under round robin or zoning. Priority ties preserve arrival order.

An optional starvation threshold promotes eligible requests oldest first after they reach the threshold. Existing reservations, incompatible floors and unavailable capacity can still delay boarding. The threshold gives priority when a suitable assignment becomes available.

## Outputs and metrics

| Artifact | Contents |
| --- | --- |
| `elevator_positions.csv` | Consecutive ticks from zero through the final drop-off and one floor column per car |
| `passenger_times.csv` | One row per completed passenger in drop-off order |
| `passenger_summary.json` | Passenger distributions and fleet and per-car statistics |
| `elevator_events.csv` | Optional assignment, pickup, drop-off and stop events. Load reflects the completed unloading or boarding batch for that car and tick |

- **Wait, ride and journey times** are pickup minus request, drop-off minus pickup, and drop-off minus request. Distributions include minimum, maximum, mean, median, population standard deviation, and P90/P95/P99, linearly interpolated at zero-based index `(n - 1) * p` for percentile fraction `p`.
- **Duration** is the final drop-off tick. An empty workload produces one time-zero position row and zero duration. **Served** counts completed journeys. Successful runs finish with zero unserved passengers. **Throughput** is completions divided by duration.
- **Distance** counts completed floor crossings, including empty travel. **Stops** counts door services, including the final service, so a shared stop is counted once. **Direction changes** count reversals between successive moving directions, including across idle time.
- **Elevator utilisation** is the fraction of elapsed car intervals spent moving or servicing doors. **Seat utilisation** is onboard passenger-ticks divided by available seat-ticks. Fleet utilisation uses total car-ticks, and fleet seat utilisation uses total seat-ticks. The final timestamp has no following interval.
- **Peak occupancy** is the largest post-boarding car load. **Peak waiting queue** counts everybody arrived and still awaiting pickup immediately before service, including passengers with reservations. **Wait threshold percentages** divide the number of waits strictly greater than each threshold by completions and multiply by 100. Empty distributions and zero-denominator rates report zero.

## Workloads and benchmarks

The workload generator supports morning and evening rush, uniform, mixed, burst, high-demand and skewed traffic. It samples exponential arrival gaps from a seeded stream, floors arrival times to ticks and uses a separate seeded stream for endpoints. Burst starts everyone at zero. High-demand uses five times the configured rate. An optional arrival window of length `D` caps arrivals at tick `D - 1`, so any overflow becomes a burst on the last tick. Decrease the rate or increase the horizon to avoid this.

```sh
python main.py --benchmark --charts --output output/benchmark
python main.py --benchmark --cases cases.json --benchmark-seeds 7 42 83
python examples/basic_simulation.py
python examples/express_elevators.py
python examples/compare_algorithms.py
python examples/compare_fairness.py
```

The default suite uses 18 cases, 3 seeds, 3 schedulers and 3 policies, for 486 runs. It varies 1, 2, 3, 5 and 10 cars, 10, 20 and 50 floors, capacities of 2, 4, 8 and 12, traffic patterns and rates, and a three-car standard versus mixed express fleet. Fleet size and capacity charts use the matched mixed-traffic baseline slices. The express chart compares the same demand and fleet size with one car restricted to express floors. Custom JSON cases can specify `BenchmarkCase` fields. The case name is required.

```json
[
  {"name": "morning", "traffic": "morning_rush", "passengers": 100, "num_floors": 20},
  {"name": "burst_aging", "traffic": "burst", "aging_weight": 2, "starvation_threshold": 30}
]
```

Each case and seed generates one workload reused for all strategies and policies. `benchmark_results.csv` contains per-run metrics and wall-clock seconds spent in `simulate`, separate from simulated ticks. `benchmark_comparison.csv` averages metrics across runs for each scheduler and policy. Its maximum, median, P95 and standard deviation columns are means of per-run statistics. The box plot pools individual waits. With `--charts`, the simulation generates position, wait histogram and per-car utilisation charts. Benchmark mode generates the seven comparison charts for the default suite.

### Example benchmark results

An earlier 486-run suite on Python 3.12 with one tick of door dwell produced the following scheduler averages across cases, seeds and fairness policies. Wait and journey times are in ticks. P95 and maximum are means of the per-run values.

| Scheduler | Mean wait | P95 wait | Max wait | Mean journey | Floors travelled | Utilisation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Round robin | 27.84 | 62.82 | 78.41 | 38.49 | 355.01 | 86.9% |
| Nearest car | 21.42 | 50.84 | 63.02 | 32.21 | 296.73 | 83.8% |
| Zone based | 27.04 | 61.83 | 76.85 | 37.84 | 325.93 | 84.5% |

| Policy | Mean wait | Median wait | P95 wait | Max wait | Wait std. dev. | Mean journey | Floors travelled | Utilisation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| FIFO | 25.76 | 23.50 | 57.97 | 71.28 | 18.25 | 36.51 | 328.06 | 85.1% |
| Efficiency | 25.21 | 22.25 | 59.86 | 74.80 | 18.82 | 35.95 | 324.27 | 84.8% |
| Aging | 25.33 | 23.13 | 57.65 | 72.20 | 18.31 | 36.08 | 325.34 | 85.2% |

Efficiency had the shortest average wait and journey and the highest tail waits in this suite. Aging recovered 2.21 ticks at P95 for an increase of 0.12 ticks in mean wait. FIFO had the lowest average run maximum and wait dispersion. In the separate three-seed nearest-car burst example, adding a 30-tick promotion threshold to efficiency reduced the mean run P95 from 60.70 to 55.98 ticks. All passengers in that burst had the same arrival time, so aging and efficiency ranked them identically before promotion.

The matched mixed-traffic comparison increased the mean wait from 18.82 ticks with three standard cars to 25.16 with two standard cars and one express car. This workload rarely matched both express endpoints. A traffic mix concentrated at express floors could give different results. Nearest car led the default suite on mean wait and distance. Different demand patterns and zone layouts can change the ranking.

## Validation and scaling

```sh
python -m pytest -q
ruff check .
ruff format --check .
```

Let **E** be the number of cars, **P** the passenger count, **Q** the peak number of unassigned requests, **S** the maximum planned stops per car and **T** the number of logged timestamps. Initial validation and sorting cost at most `O(PE + P log P)`. Core tick work and position logging take `O(TE)` outside dispatch and passenger actions. Dispatch scans at most `O((T + P)Q)` requests across all ticks and successful assignments, with up to E car proposals per scan. Each proposal checks up to S pickup insertions and scans each candidate route. Including copying and comparing grouped passenger IDs, a conservative per-proposal bound is `O((S + 1)(S + P))`. FIFO often exits the queue scan early. Summary distributions require `O(P log P)` sorting.

Retained position, passenger and event records use `O(TE + P)` space. Working state includes the fleet, route and queue data, service-floor configuration, and temporary candidate routes. A single proposal can temporarily hold `O((S + 1)(S + P))` route data in the worst case. The simulator advances and logs every tick, so sparse workloads with large timestamp gaps still incur tick and storage costs. It does not model transfers, acceleration, variable boarding times, passenger abandonment or failures. Future improvements could stream the position table, cache repeated offer calculations after profiling, or compare more flexible route insertion strategies against the existing capacity and causality tests.
