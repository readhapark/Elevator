"""Headless Matplotlib charts built from simulation and benchmark results."""

from pathlib import Path

from .analytics import SimulationResult
from .benchmark import BenchmarkResult, comparison_table


def pyplot():
    try:
        import matplotlib
    except ModuleNotFoundError as error:
        raise RuntimeError(
            "charts require the analytics extra (pip install '.[analytics]')"
        ) from error
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    return plt


def save_chart(plt, ax, directory: Path, name: str, ylabel: str, xlabel: str = "") -> Path:
    ax.set(xlabel=xlabel, ylabel=ylabel)
    ax.grid(axis="y", alpha=0.25)
    path = directory / f"{name}.png"
    ax.figure.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(ax.figure)
    return path


def simulation_charts(result: SimulationResult, directory: str | Path) -> list[Path]:
    plt = pyplot()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    _, ax = plt.subplots()
    times = [row["time"] for row in result.positions]
    for key in result.positions[0]:
        if key != "time":
            ax.step(times, [row[key] for row in result.positions], where="post", label=key)
    ax.legend()
    paths = [save_chart(plt, ax, directory, "elevator_positions", "Floor", "Simulation tick")]

    _, ax = plt.subplots()
    ax.hist([journey.wait_time for journey in result.passengers], bins="auto")
    paths.append(save_chart(plt, ax, directory, "wait_histogram", "Passengers", "Wait (ticks)"))

    _, ax = plt.subplots()
    cars = result.summary["elevators"]
    ax.bar([str(car["elevator_id"]) for car in cars], [100 * car["utilisation"] for car in cars])
    ax.set_ylim(0, 100)
    paths.append(
        save_chart(plt, ax, directory, "elevator_utilisation", "Busy time (%)", "Elevator")
    )
    return paths


def benchmark_charts(result: BenchmarkResult, directory: str | Path) -> list[Path]:
    plt = pyplot()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    _, ax = plt.subplots()
    waits = result.waits_by_algorithm
    ax.boxplot(list(waits.values()), tick_labels=list(waits))
    paths.append(save_chart(plt, ax, directory, "wait_by_algorithm", "Passenger wait (ticks)"))

    by_algorithm = comparison_table(result.rows, ("algorithm",))
    labels = [row["algorithm"] for row in by_algorithm]
    _, ax = plt.subplots()
    ax.bar(labels, [row["average_wait"] for row in by_algorithm])
    paths.append(save_chart(plt, ax, directory, "mean_wait_by_algorithm", "Mean wait (ticks)"))

    _, ax = plt.subplots()
    ax.bar(
        [i - 0.2 for i in range(len(labels))],
        [r["maximum_wait"] for r in by_algorithm],
        width=0.4,
        label="Mean of run maxima",
    )
    ax.bar(
        [i + 0.2 for i in range(len(labels))],
        [r["p95_wait"] for r in by_algorithm],
        width=0.4,
        label="Mean of run P95s",
    )
    ax.set_xticks(range(len(labels)), labels)
    ax.legend()
    paths.append(save_chart(plt, ax, directory, "tail_wait_by_algorithm", "Wait (ticks)"))

    for field, prefix, xlabel in (
        ("elevators", "fleet_", "Elevators"),
        ("capacity", "capacity_", "Seats per elevator"),
    ):
        slice_rows = comparison_table(
            (r for r in result.rows if r["case"] == "baseline" or r["case"].startswith(prefix)),
            ("algorithm", field),
        )
        if slice_rows:
            _, ax = plt.subplots()
            for label in labels:
                selected = sorted(
                    (r for r in slice_rows if r["algorithm"] == label), key=lambda row: row[field]
                )
                if selected:
                    ax.plot(
                        [r[field] for r in selected],
                        [r["average_wait"] for r in selected],
                        marker="o",
                        label=label,
                    )
            ax.legend()
            paths.append(
                save_chart(plt, ax, directory, f"wait_vs_{field}", "Mean wait (ticks)", xlabel)
            )

    _, ax = plt.subplots()
    policies = comparison_table(result.rows, ("fairness",))
    for row in policies:
        ax.scatter(row["average_wait"], row["p95_wait"], label=row["fairness"])
    ax.legend()
    paths.append(
        save_chart(
            plt,
            ax,
            directory,
            "fairness_vs_efficiency",
            "Mean run P95 wait (ticks)",
            "Mean wait (ticks)",
        )
    )

    express = comparison_table(
        (r for r in result.rows if r["case"] in {"baseline", "express"}), ("express",)
    )
    if len(express) == 2:
        _, ax = plt.subplots()
        ax.bar(
            ["Express fleet" if r["express"] else "Standard fleet" for r in express],
            [r["average_wait"] for r in express],
        )
        paths.append(save_chart(plt, ax, directory, "standard_vs_express", "Mean wait (ticks)"))
    return paths
