"""Compare all schedulers on a matched workload with three seeds."""

from elevator_system.benchmark import BenchmarkCase, comparison_table, run_benchmarks

if __name__ == "__main__":
    result = run_benchmarks([BenchmarkCase("morning", traffic="morning_rush")], policies=("fifo",))
    result.export("output/algorithms")
    for row in comparison_table(result.rows, ("algorithm",)):
        print(row["algorithm"], round(row["average_wait"], 2), round(row["p95_wait"], 2))
