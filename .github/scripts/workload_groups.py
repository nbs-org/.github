"""NBS build/test targets, presets, and component grouping."""

COMPONENTS: list[tuple[str, str, str]] = [
    ("blockstore", "cloud/blockstore/apps/", "cloud/blockstore/"),
    ("filestore", "cloud/filestore/apps/", "cloud/filestore/"),
    ("disk_manager", "cloud/disk_manager/", "cloud/disk_manager/"),
    ("tasks", "cloud/tasks/", "cloud/tasks/"),
    ("storage", "cloud/storage/", "cloud/storage/"),
    ("fastshard", "cloud/fastshard/", "cloud/fastshard/"),
]

COMPONENT_TARGETS = {name: (build, test) for name, build, test in COMPONENTS}

SAN_COMPONENTS = {"blockstore", "filestore", "storage", "fastshard"}
SAN_TYPES = ("asan", "tsan", "msan", "ubsan")

TEST_TYPE_REGULAR = "unittest,clang_tidy,gtest,py3test,py2test,pytest,flake8,black,py2_flake8,go_test,gofmt,govet"
TEST_TYPE_SAN = "unittest,clang_tidy,gtest,py3test,py2test,pytest"

SAN_PRESET = {
    "asan": ("release-asan", "-asan"),
    "tsan": ("release-tsan", "-tsan"),
    "msan": ("release-msan", "-msan"),
    "ubsan": ("release-ubsan", "-ubsan"),
}

# Explicit join rules (priority order):
# If ALL components in a group are present -> they will be emitted as ONE shard.
JOIN_GROUPS = [
    ["tasks", "storage", "fastshard"],
    ["tasks", "storage"],
    # tasks is not san-eligible, so sanitizer runs only see storage + fastshard
    ["storage", "fastshard"],
    # Add more rules if needed, e.g.:
    # ["disk_manager", "tasks"],
]


def group_components(components: list[str]) -> list[list[str]]:
    """
    Apply JOIN_GROUPS rules over a component list.
    Returns list of groups (each group is list[str]) in stable order.
    """
    remaining = list(components)
    remaining_set = set(remaining)

    groups: list[list[str]] = []

    # Apply join rules in priority order
    for rule in JOIN_GROUPS:
        rule_set = set(rule)
        if rule_set.issubset(remaining_set):
            groups.append(rule[:])  # preserve rule order
            remaining_set -= rule_set
            remaining = [c for c in remaining if c not in rule_set]

    # Leftovers as singletons (preserve original order)
    for c in remaining:
        groups.append([c])

    return groups
