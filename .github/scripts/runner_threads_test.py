import pytest

from .runner_threads import calculate_threads


@pytest.mark.parametrize("cpus", [1, 2, 4, 8, 32, 80, 96, 224, 256])
@pytest.mark.parametrize("sizes", ["small", "small,medium", "small,medium,large"])
def test_threads_stay_within_available_capacity(cpus, sizes):
    threads = calculate_threads(cpus, sizes)
    assert threads["build_threads"] == cpus
    assert 1 <= threads["link_threads"] <= cpus
    assert 1 <= threads["test_threads"] <= cpus
    if "large" in sizes and cpus >= 6:
        assert threads["test_threads"] * 6 <= cpus
    elif cpus >= 4:
        assert threads["test_threads"] * 4 <= cpus


@pytest.mark.parametrize(
    "cpus,sizes", [(0, "small"), (-1, "large"), (8, ""), (8, "huge")]
)
def test_invalid_capacity_and_workloads_are_rejected(cpus, sizes):
    with pytest.raises(ValueError):
        calculate_threads(cpus, sizes)
