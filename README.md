# Elevator

Elevator is a deterministic Python simulator for comparing online dispatch strategies in a multi-floor building. It models independent elevator movement, shared rides, capacity limits, express cars and queues, and reports both passenger experience and fleet performance.

**Estimated project time** is 10–12 hours.

## Install and run

Python 3.11 or later is required. The simulation core uses the standard library. Install the development and chart extras to run pytest, Ruff and Matplotlib.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,analytics]'

python main.py --elevators 3 --floors 20 --capacity 8 \
  --fairness efficiency --passengers 100 \
  --traffic morning_rush --seed 42 --events --charts --output output/morning

elevator-sim --help
```

Use `python -m pip install -e .` for the core and CLI without chart or test dependencies.

### Supply requests

CSV uses the header below. Passenger IDs in CSV are strings, including any leading zeros.

```csv
time,id,source,dest
0,P1,0,5
2,P2,3,8
4,P3,7,0
```

JSON accepts an array of objects with the same four fields. The Python API accepts mappings or immutable `Request` objects. JSON and Python IDs can be integers or nonempty strings. IDs must be unique, times must be nonnegative integers, and endpoints must be different and within the building. Input may be unsorted. Requests with equal timestamps enter the arrival batch in input order. The fairness policy determines the order of assignment within that batch.

```sh
python main.py --input requests.csv --elevators 5 --floors 20 --capacity 8 \
  --algorithm round_robin --output output/from-file
```

```python
from elevator_system import simulate

result = simulate(
    requests=[
        {"time": 0, "id": "P1", "source": 0, "dest": 5},
        {"time": 2, "id": "P2", "source": 3, "dest": 8},
        {"time": 4, "id": "P3", "source": 7, "dest": 0},
    ],
    num_elevators=3,
    num_floors=10,
    max_passengers=4,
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
| `algorithm` | `--algorithm` | `min_total_journey` (default), `nearest_car`, `round_robin`, `zone_based` or `earliest_dropoff` |
| `initial_positions` | `--initial-positions 0 5` | Floor 0 for standard cars, lowest permitted floor for each express car |
| `travel_time_per_floor` | `--travel-time` | 1 tick per floor crossing |
| `door_duration` | `--door-duration` | 0 ticks. Set a positive value to model optional door dwell |
| `express_stops` | `--express-stops '{"2":[0,5,10,15,19]}'` | All cars serve all floors unless restricted here |
| `zones` | `--zones '{"0":[0,1],"1":[2,3]}'` | Custom pickup preferences by car for `zone_based`. Omitted cars use automatic zones |
| `fairness` | `--fairness` | `fifo` (default) or `efficiency` |
| `wait_thresholds` | `--wait-thresholds 10 30 60` | Report the percentage of passengers waiting strictly longer than each threshold |

Express cars may traverse any floor at the usual speed. Passenger service requires permission at both endpoints. Initial positions can be at any valid floor, even when service is restricted there. Validation rejects requests with no eligible car. Journeys use a single car.

## Simulation model

Each tick starts at the last fully reached floor. The engine releases this tick's requests, unloads cars at service stops, dispatches arrived requests, boards assigned passengers, and records positions. If any future or active requests remain, each car advances through one door, movement or idle interval and the clock increments. The engine returns the result after logging the final drop-off tick. With slow travel, the logged floor remains at the last reached floor until the crossing finishes. A floor crossing in progress commits the car to that adjacent floor. Pickup and drop-off happen within the current tick. By default a car can depart immediately after boarding or unloading and reach the next floor on the following tick. A positive door duration adds stationary ticks after each stop, including after boarding. The log includes one row for every tick from zero through the final drop-off, even when no car moves or no requests arrive.

```mermaid
sequenceDiagram
    participant A as Arrival queue
    participant E as Engine
    participant D as Dispatcher
    participant C as Elevator fleet
    A->>E: Requests with timestamp t
    E->>C: Unload cars at service stops
    E->>D: Arrived unassigned passengers and current cars
    loop For each assignment
        D->>D: Build or refresh offers and choose the next request and car
        D->>C: Commit the selected car's route
    end
    D-->>E: Assigned passengers for the event log
    E->>C: Board passengers
    E->>E: Log positions at t
    E->>C: Advance one interval if work remains
```

```mermaid
flowchart LR
    Workload["CSV, JSON or seeded workload"] --> CLI["CLI"]
    CLI --> API["simulate()"]
    API --> Engine["Simulation engine and arrival queue"]
    Engine --> Models["Passenger and elevator state"]
    Engine --> Dispatcher["Request priority and reservation commits"]
    Dispatcher --> Routing["Feasible routes and estimated costs"]
    Dispatcher --> Strategy["Elevator selection strategy"]
    Strategy -.->|Route objective| Routing
    Engine --> Analytics["Journey records and metrics"]
    Analytics --> Result["SimulationResult"]
    Result --> Exports["CSV and JSON exports"]
    Result --> Charts["Optional Matplotlib charts"]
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
    }
```

The engine validates and sorts the input once, then retains future requests in its own deque. A serviced stop sets the car state to `DoorOpen`. With zero door delay, the stop adds no stationary interval. The dispatcher sees only arrived passengers and current elevator state. Strategy objects receive a single arrived passenger and the eligible route offers for that passenger. Tests vary future requests and compare the position and event prefixes for every scheduler and fairness policy. A progress guard checks for active passengers with no remaining car work and enforces a conservative completion bound derived from the maximum distance between stops and the number of passenger events.

### Scheduling and capacity

- **Round robin** rotates through eligible cars after each assignment and skips incompatible cars or cars without a feasible route.
- **Nearest car** uses the earliest predicted pickup, then added floor crossings, then car ID. ETA includes committed travel, queued stops and door intervals. Later requests can change the realised pickup time.
- **Earliest drop-off** ranks candidate routes and cars by the estimated time until the new passenger reaches their destination. Pickup ETA, added floor crossings and car ID break ties.
- **Minimum total journey** ranks routes and cars by the new passenger’s predicted time until drop-off plus any extra journey time for passengers already assigned to the car. Pickup ETA, added floor crossings and car ID break ties. The cost only considers passengers and routes known at assignment time.
- **Zone based** prefers a designated car or group according to pickup floor and uses nearest-car scoring within each preference group. Automatic contiguous zones use `floor * num_elevators // num_floors`. Ineligible preferred cars are skipped. The destination can be outside the zone.

All strategies share a route planner. It tries pickup and drop-off insertions on an existing directional sweep. A pickup on the existing route can reserve space freed by an earlier drop-off, even if the destination extends the route. Every compatible car can also offer a trip after its existing route, once its current and reserved passengers have been dropped off. This lets the dispatcher assign every valid request on its arrival tick. The assignment is binding and the passenger boards when the car reaches the pickup floor. Each proposal is checked from the current load through the full route, with drop-offs freeing space before pickups. Adjacent same-floor visits merge to allow shared boarding and unloading. Existing stop order is preserved. Bursts can create long routes when many passengers reserve places on the same car.

### Fairness

FIFO considers simultaneous requests in input order. Efficiency considers the request with the lowest available pickup ETA first. The elevator strategy then selects a car for that request. Its choice can differ from the car that supplied the best pickup ETA. Priority ties preserve input order for requests arriving on the same tick.

After each reservation, the dispatcher updates the selected car’s route. Efficiency reuses the other cars’ offers for the remaining requests on that tick and refreshes only the selected car’s offers. All valid requests are assigned on arrival. Existing reservations can still delay boarding.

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

The default suite uses 18 cases, 3 seeds, 5 schedulers and 2 policies, for 540 runs. Benchmark cases use the simulation timing defaults, including zero door delay. To set a different door duration, run a single simulation with `--door-duration`. It varies 1, 2, 3, 5 and 10 cars, 10, 20 and 50 floors, capacities of 2, 4, 8 and 12, traffic patterns and rates, and a three-car standard versus mixed express fleet. Fleet size and capacity charts use the matched mixed-traffic baseline slices. The express chart compares the same demand and fleet size with one car restricted to express floors. Custom JSON cases can specify `BenchmarkCase` fields. The case name is required.

```json
[
  {"name": "morning", "traffic": "morning_rush", "passengers": 100, "num_floors": 20},
  {"name": "burst", "traffic": "burst"}
]
```

Each case and seed generates one workload reused for all strategies and policies. `benchmark_results.csv` contains per-run metrics and wall-clock seconds spent in `simulate`, separate from simulated ticks. `benchmark_comparison.csv` averages metrics across runs for each scheduler and policy. Its maximum, median, P95 and standard deviation columns are means of per-run statistics. The box plot pools individual waits. With `--charts`, the simulation generates position, wait histogram and per-car utilisation charts. Benchmark mode generates the seven comparison charts for the default suite.

### Benchmark results with zero door delay

The default suite ran 540 simulations on Python 3.12 with `door_duration=0`. Each scheduler used the same 18 cases and three seeds under both policies. The table averages across cases, seeds and policies. Times are in simulation ticks, and P95 and maximum waits are means of the per-run values.

| Scheduler | Mean wait | P95 wait | Max wait | Mean journey | Floors travelled | Utilisation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Round robin | 24.88 | 54.92 | 69.11 | 33.43 | 405.24 | 85.5% |
| Nearest car | 14.26 | 31.43 | 38.42 | 22.81 | 301.84 | 81.7% |
| Earliest drop-off | 14.26 | 31.43 | 38.42 | 22.81 | 301.84 | 81.7% |
| Minimum total journey | 14.26 | 31.43 | 38.42 | 22.81 | 301.84 | 81.7% |
| Zone based | 35.89 | 87.84 | 105.01 | 44.44 | 407.59 | 73.0% |

#### Minimum total journey by passenger priority

| Priority | Runs | Mean wait | P95 wait | Max wait | Mean journey | Floors travelled | Utilisation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| FIFO | 54 | 14.15 | 30.95 | 37.67 | 22.70 | 302.46 | 82.1% |
| Efficiency | 54 | 14.37 | 31.90 | 39.17 | 22.92 | 301.22 | 81.3% |

For minimum total journey, FIFO averaged 0.22 fewer journey ticks and a lower P95 wait. Efficiency used 1.24 fewer floor crossings per run on average.

Nearest car, earliest drop-off and minimum total journey produced identical journey, wait and fleet metrics in all 108 matched case–seed–policy comparisons. With zero door delay, passengers ride directly toward their destinations and stops along an existing route add no time for riders already assigned.

In the two-passenger regression example, both policies gave identical results across the three schedulers with zero door delay. The existing passenger’s trip took 8 ticks and the new passenger’s trip took 2. With two ticks of door delay, minimum total journey reduced their combined journey time from 20 to 18 ticks compared with earliest drop-off.

## Validation and scaling

```sh
python -m pytest -q
ruff check .
ruff format --check .
```

Let **E** be the number of cars, **P** the passenger count, **Q** the peak number of unassigned requests, **S** the maximum planned stops per car and **T** the number of logged timestamps. Initial validation and sorting cost at most `O(PE + P log P)`. Core tick work and position logging take `O(TE)` outside dispatch and passenger actions. For a batch of N simultaneous requests, FIFO evaluates at most `O(NE)` car proposals. Efficiency computes the initial `O(NE)` proposals, then refreshes only the chosen car for each remaining request after each assignment, for at most `O(NE + N²)` proposals. Comparing the cached offers can still take `O(N²E)` inexpensive comparisons per batch. Each proposal checks up to S pickup insertions and scans each candidate route. Including copying and comparing grouped passenger IDs, a conservative per-proposal bound is `O((S + 1)(S + P))`. FIFO evaluates only the next request in arrival order. Summary distributions require `O(P log P)` sorting.

Retained position, passenger and event records use `O(TE + P)` space. Working state includes the fleet, route and queue data, service-floor configuration, and temporary candidate routes. Efficiency caches up to `O(QE)` offers and their proposed routes for the current tick. A single proposal can temporarily hold `O((S + 1)(S + P))` route data in the worst case. The simulator advances and logs every tick, so sparse workloads with large timestamp gaps still incur tick and storage costs. It does not model transfers, acceleration, variable boarding times, passenger abandonment or failures. Future improvements could stream the position table, profile ranking and route construction on larger workloads, or compare more flexible route insertion strategies against the existing capacity and causality tests.
