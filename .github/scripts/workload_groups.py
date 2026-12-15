"""Component grouping shared by the NBS workflow matrix planners."""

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
