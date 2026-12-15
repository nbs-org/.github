#!/usr/bin/env python3
"""Validate the App dispatch contract and construct a bounded execution matrix."""

import json
import os
import re

from .workload_groups import group_components

COMPONENTS = {
    "blockstore": ("cloud/blockstore/apps/", "cloud/blockstore/"),
    "filestore": ("cloud/filestore/apps/", "cloud/filestore/"),
    "disk_manager": ("cloud/disk_manager/", "cloud/disk_manager/"),
    "tasks": ("cloud/tasks/", "cloud/tasks/"),
    "storage": ("cloud/storage/", "cloud/storage/"),
    "fastshard": ("cloud/fastshard/", "cloud/fastshard/"),
}
SAN_COMPONENTS = {"blockstore", "filestore", "storage", "fastshard"}
PROFILES = {"build-test", "pre-commit", "workflow-validation"}
REGULAR_TESTS = "unittest,clang_tidy,gtest,py3test,py2test,pytest,flake8,black,py2_flake8,go_test,gofmt,govet"
SAN_TESTS = "unittest,clang_tidy,gtest,py3test,py2test,pytest"


def validate(event, env):
    inputs = event.get("inputs", {})
    expected_keys = {
        "request_id",
        "source_repository",
        "pr_number",
        "head_sha",
        "base_sha",
        "workflow_sha",
        "plan",
        "policy_digest",
    }
    if set(inputs) != expected_keys or any(
        not isinstance(v, str) for v in inputs.values()
    ):
        raise ValueError("invalid dispatch inputs")
    source_repository = env.get("APP_SOURCE_REPOSITORY", "ydb-platform/nbs")
    if (
        source_repository not in {"ydb-platform/nbs", "nbs-org/nbs"}
        or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
        or env.get("GITHUB_RUN_ATTEMPT") != "1"
        or not re.fullmatch(r"[1-9][0-9]*", env.get("APP_BOT_ID", ""))
        or env.get("GITHUB_ACTOR_ID") != env.get("APP_BOT_ID")
        or env.get("GITHUB_REPOSITORY") != "nbs-org/.github"
        or inputs["source_repository"] != source_repository
        or inputs["workflow_sha"] != env.get("GITHUB_WORKFLOW_SHA")
    ):
        raise ValueError("unauthorized dispatch context")
    for key in ("head_sha", "base_sha", "workflow_sha"):
        if not re.fullmatch(r"[a-f0-9]{40}", inputs[key]):
            raise ValueError("invalid revision")
    if not re.fullmatch(r"[a-f0-9]{32}", inputs["request_id"]):
        raise ValueError("invalid request identity")
    if not re.fullmatch(r"[a-f0-9]{64}", inputs["policy_digest"]):
        raise ValueError("invalid policy identity")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", inputs["pr_number"]):
        raise ValueError("invalid PR number")
    if len(inputs["plan"].encode()) > 4096:
        raise ValueError("plan too large")
    plan = json.loads(inputs["plan"])
    if not isinstance(plan, dict) or plan.keys() - {"rebase"} != {
        "profiles",
        "components",
        "sanitizers",
        "large_tests",
        "arm64",
    }:
        raise ValueError("invalid plan fields")
    for key, allowed in (
        ("profiles", PROFILES),
        ("components", set(COMPONENTS)),
        ("sanitizers", {"asan", "tsan", "msan", "ubsan"}),
    ):
        values = plan[key]
        if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
            raise ValueError("invalid plan values")
        if len(set(values)) != len(values) or not set(values) <= allowed:
            raise ValueError("invalid plan values")
    if (
        not plan["profiles"]
        or type(plan["large_tests"]) is not bool
        or type(plan["arm64"]) is not bool
        or type(plan.get("rebase", False)) is not bool
    ):
        raise ValueError("invalid plan options")
    return plan


def matrix(plan, base_sha, *, split_runners=False):
    components = plan["components"] or list(COMPONENTS)

    def row(selected, sanitizer="", arm=False, component=""):
        return {
            "component": component,
            "build_target": ",".join(COMPONENTS[c][0] for c in selected),
            "test_target": ",".join(COMPONENTS[c][1] for c in selected),
            "build_preset": "release-" + sanitizer if sanitizer else "relwithdebinfo",
            "test_type": SAN_TESTS if sanitizer else REGULAR_TESTS,
            "test_size": (
                "small,medium,large" if plan["large_tests"] else "small,medium"
            ),
            "number_of_retries": "1" if sanitizer or arm else "3",
            "run_tests": not arm,
            "target_platform": "default-linux-armv9a_grace" if arm else "",
            "rebase_base_sha": base_sha if plan.get("rebase", False) else "",
        }

    if split_runners:
        rows = [
            row(group, component="_".join(group))
            for group in group_components(sorted(components))
        ]
    else:
        rows = [row(components)]
    sanitized = [c for c in components if c in SAN_COMPONENTS]
    if sanitized:
        rows.extend(row(sanitized, san) for san in plan["sanitizers"])
    if plan["arm64"]:
        rows.append(row(components, arm=True))
    # Four regular component groups, four sanitizers and one ARM build.
    if len(rows) > 9:
        raise ValueError("matrix exceeds nine workloads")
    return {"include": rows}


def main():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as stream:
        event = json.load(stream)
    plan = validate(event, os.environ)
    base_sha = event["inputs"]["base_sha"]
    split_runners = os.environ.get("NEBIUS_SPLIT_RUNNERS") == "true"
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(
            "matrix="
            + json.dumps(
                matrix(plan, base_sha, split_runners=split_runners), separators=(",", ":")
            )
            + "\n"
        )
        validation_matrix = matrix(plan, base_sha, split_runners=split_runners)
        if not plan["large_tests"]:
            for row in validation_matrix["include"]:
                row["test_size"] = "small"
        output.write(
            "validation-matrix="
            + json.dumps(validation_matrix, separators=(",", ":"))
            + "\n"
        )
        for profile in sorted(PROFILES):
            output.write(
                profile + "=" + str(profile in plan["profiles"]).lower() + "\n"
            )


if __name__ == "__main__":
    main()
