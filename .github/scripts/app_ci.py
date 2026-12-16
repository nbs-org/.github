#!/usr/bin/env python3
"""Validate an App dispatch and feed the approved options to the NBS planner."""

import json
import os
import re
from pathlib import Path

from .pr_build_and_test_matrix_plan import Inputs, build_matrix
from .workload_groups import COMPONENT_TARGETS, SAN_TYPES

NBS_PROFILES = {"build-test", "pre-commit", "workflow-validation"}
TARGET_PROFILES = {"workflow-validation", "vscode-extension"}
PROFILES = NBS_PROFILES | TARGET_PROFILES
PLAN_LISTS = {
    "profiles": PROFILES,
    "components": COMPONENT_TARGETS.keys(),
    "sanitizers": SAN_TYPES,
}
PLAN_FLAGS = {"large_tests", "arm64"}
JOB_FIELDS = (
    "build_target",
    "test_target",
    "build_preset",
    "test_type",
    "test_size",
    "run_tests",
    "target_platform",
)
DISPATCH_PATTERNS = {
    "request_id": r"[a-f0-9]{32}",
    "pr_number": r"[1-9][0-9]{0,9}",
    "head_sha": r"[a-f0-9]{40}",
    "base_sha": r"[a-f0-9]{40}",
    "workflow_sha": r"[a-f0-9]{40}",
    "policy_digest": r"[a-f0-9]{64}",
}


def validate(event, env):
    """Check who dispatched this run and which workflow and source it can use."""
    inputs = event.get("inputs")
    fields = DISPATCH_PATTERNS.keys() | {"source_repository", "plan"}
    if not isinstance(inputs, dict) or inputs.keys() != fields:
        raise ValueError("invalid dispatch input fields")
    if any(not isinstance(value, str) for value in inputs.values()):
        raise ValueError("dispatch inputs must be strings")

    for name, pattern in DISPATCH_PATTERNS.items():
        if not re.fullmatch(pattern, inputs[name]):
            raise ValueError(f"invalid dispatch input: {name}")

    bot = env.get("APP_BOT_ID", "")
    if (
        not re.fullmatch(r"[1-9][0-9]*", bot)
        or env.get("GITHUB_ACTOR_ID") != bot
        or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
        or env.get("GITHUB_RUN_ATTEMPT") != "1"
    ):
        raise ValueError(
            "unauthorized dispatch context: expected the App's first attempt"
        )

    target = env.get("GITHUB_REPOSITORY")
    if target != "nbs-org/.github" or inputs["workflow_sha"] != env.get(
        "GITHUB_WORKFLOW_SHA"
    ):
        raise ValueError(
            "unauthorized dispatch context: wrong repository or workflow revision"
        )

    plan = parse_plan(inputs["plan"])
    target_profile = env.get("APP_TARGET_PROFILE")
    if inputs["source_repository"] == target:
        if env.get("APP_MANAGES_TARGET_PRS") != "true":
            raise ValueError(
                "unauthorized dispatch context: target PR checks are disabled"
            )
        if (
            target_profile not in TARGET_PROFILES
            or plan["profiles"] != [target_profile]
            or plan["components"]
            or plan["sanitizers"]
            or any(plan.get(name, False) for name in PLAN_FLAGS | {"rebase"})
        ):
            raise ValueError(
                "target PR plan must select only the profile for this workflow"
            )
    else:
        source = env.get("APP_SOURCE_REPOSITORY", "ydb-platform/nbs")
        if (
            target_profile == "vscode-extension"
            or source not in {"ydb-platform/nbs", "nbs-org/nbs"}
            or inputs["source_repository"] != source
        ):
            raise ValueError(
                "unauthorized dispatch context: wrong repository or workflow revision"
            )
        if set(plan["profiles"]) - NBS_PROFILES:
            raise ValueError("unsupported NBS PR profile")
    return plan


def parse_plan(raw_plan):
    if len(raw_plan.encode()) > 4096:
        raise ValueError("plan too large")
    plan = json.loads(raw_plan)
    fields = PLAN_LISTS.keys() | PLAN_FLAGS
    if not isinstance(plan, dict) or plan.keys() - {"rebase"} != fields:
        raise ValueError("invalid plan fields")

    for name, allowed in PLAN_LISTS.items():
        values = plan[name]
        if not isinstance(values, list) or any(
            not isinstance(value, str) or value not in allowed for value in values
        ):
            raise ValueError(f"invalid plan values: {name}")
        if len(set(values)) != len(values):
            raise ValueError(f"duplicate plan values: {name}")
    if not plan["profiles"]:
        raise ValueError("plan has no profiles")
    for flag in PLAN_FLAGS | {"rebase"}:
        if type(plan.get(flag, False)) is not bool:
            raise ValueError(f"invalid plan option: {flag}")
    return plan


def matrix(plan, base_sha, *, split_runners=False):
    """Convert the NBS planner's workloads to the reusable workflow's inputs."""
    workloads = build_matrix(
        Inputs(
            scheduling_type="scaleset",
            has_on_demand_label=False,
            has_pooled_label=False,
            has_hybrid_label=False,
            contains=dict.fromkeys(plan["components"], True),
            has_san=dict.fromkeys(plan["sanitizers"], True),
            has_large_tests_label=plan["large_tests"],
            has_arm64_label=plan["arm64"],
        ),
        split_runners=split_runners,
    )
    rows = []
    for workload in workloads:
        row = {name: workload[name] for name in JOB_FIELDS}
        row.update(
            component=workload.get("component", ""),
            number_of_retries=str(workload["number_of_retries"]),
            rebase_base_sha=base_sha if plan.get("rebase", False) else "",
        )
        rows.append(row)

    # Without storage, tasks and fastshard can each need their own group.
    # Five standard groups, four sanitizer jobs, and one ARM build can coexist.
    if len(rows) > 10:
        raise ValueError("matrix exceeds ten workloads")
    return {"include": rows}


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    plan = validate(event, os.environ)
    build = {"include": []}
    if event["inputs"]["source_repository"] != os.environ["GITHUB_REPOSITORY"]:
        build = matrix(
            plan,
            event["inputs"]["base_sha"],
            split_runners=os.environ.get("NEBIUS_SPLIT_RUNNERS") == "true",
        )
        if "build-test" not in plan["profiles"] and not plan["large_tests"]:
            build = {
                "include": [dict(row, test_size="small") for row in build["include"]]
            }

    outputs = {"matrix": build}
    outputs.update(
        {profile: profile in plan["profiles"] for profile in sorted(PROFILES)}
    )
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for name, value in outputs.items():
            encoded = json.dumps(value, separators=(",", ":"))
            print(f"{name}={encoded}", file=output)


if __name__ == "__main__":
    main()
