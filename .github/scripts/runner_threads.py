"""Size work to the CPUs actually available on this scale-set runner."""

import os


def calculate_threads(cpus, test_sizes):
    if cpus < 1:
        raise ValueError("Runner must expose at least one CPU")
    sizes = {size.strip() for size in test_sizes.split(",")}
    if not sizes or not sizes <= {"small", "medium", "large"}:
        raise ValueError("Test sizes must be small, medium, large, or a combination")
    test_threads = max(1, cpus // (6 if "large" in sizes else 4))
    return {
        "build_threads": cpus,
        "test_threads": test_threads,
        "link_threads": min(cpus, test_threads * 2),
    }


def main():
    cpus = (
        len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else os.cpu_count()
    )
    if cpus is None:
        raise ValueError("Cannot determine runner CPU capacity")
    threads = calculate_threads(cpus, os.environ["TESTS_SIZE"])
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        for name, count in threads.items():
            stream.write(f"{name}={count}\n")


if __name__ == "__main__":
    main()
