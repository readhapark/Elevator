"""Compare priority policies on the same burst workloads."""

from elevator_system.benchmark import BenchmarkCase, comparison_table, run_benchmarks

if __name__ == "__main__":
    cases = [
        BenchmarkCase("burst", traffic="burst"),
        BenchmarkCase("burst_with_promotion", traffic="burst", starvation_threshold=30),
    ]
    result = run_benchmarks(cases, algorithms=("nearest_car",))
    result.export("output/fairness")
    for row in comparison_table(result.rows, ("case", "fairness")):
        print(
            row["case"], row["fairness"], round(row["average_wait"], 2), round(row["p95_wait"], 2)
        )
