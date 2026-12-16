import copy
import json

import pytest

from . import app_ci as APP


def dispatch():
    plan = {
        "profiles": ["build-test", "pre-commit"],
        "components": ["blockstore", "tasks"],
        "sanitizers": ["asan"],
        "large_tests": False,
        "arm64": True,
    }
    inputs = {
        "request_id": "a" * 32,
        "source_repository": "ydb-platform/nbs",
        "pr_number": "123",
        "head_sha": "b" * 40,
        "base_sha": "c" * 40,
        "workflow_sha": "d" * 40,
        "plan": json.dumps(plan),
        "policy_digest": "e" * 64,
    }
    env = {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_ACTOR_ID": "42",
        "APP_BOT_ID": "42",
        "GITHUB_REPOSITORY": "nbs-org/.github",
        "GITHUB_WORKFLOW_SHA": "d" * 40,
    }
    return {"inputs": inputs}, env


def test_app_plan_preserves_standard_sanitizer_and_arm_workloads():
    event, env = dispatch()
    plan = APP.validate(event, env)
    rows = APP.matrix(plan, event["inputs"]["base_sha"])["include"]
    assert all(row["rebase_base_sha"] == "" for row in rows)
    assert len(rows) == 3
    assert rows[0]["build_target"] == "cloud/blockstore/apps/,cloud/tasks/"
    assert rows[0]["number_of_retries"] == "3"
    assert rows[0]["test_size"] == "small,medium"
    assert rows[1]["build_target"] == "cloud/blockstore/apps/"
    assert rows[1]["build_preset"] == "release-asan"
    assert rows[1]["number_of_retries"] == "1"
    assert rows[2]["target_platform"] == "default-linux-armv9a_grace"
    assert rows[2]["run_tests"] is False


@pytest.mark.parametrize(
    "profiles,large_tests,size",
    [
        (["workflow-validation"], False, "small"),
        (["workflow-validation"], True, "small,medium,large"),
        (["build-test", "workflow-validation"], False, "small,medium"),
    ],
)
def test_dispatch_uses_one_build_matrix(
    tmp_path, monkeypatch, profiles, large_tests, size
):
    event, env = dispatch()
    plan = json.loads(event["inputs"]["plan"])
    plan.update(profiles=profiles, large_tests=large_tests, sanitizers=[], arm64=False)
    event["inputs"]["plan"] = json.dumps(plan)
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(event))
    output_file = tmp_path / "output"
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setenv("NEBIUS_SPLIT_RUNNERS", "false")

    APP.main()

    outputs = {
        name: json.loads(value)
        for name, value in (
            line.split("=", 1) for line in output_file.read_text().splitlines()
        )
    }
    assert {row["test_size"] for row in outputs["matrix"]["include"]} == {size}
    assert outputs["workflow-validation"]
    assert outputs["build-test"] == ("build-test" in profiles)


@pytest.mark.parametrize(
    "field,value",
    [
        ("GITHUB_EVENT_NAME", "pull_request_target"),
        ("GITHUB_RUN_ATTEMPT", "2"),
        ("GITHUB_ACTOR_ID", "99"),
        ("APP_BOT_ID", ""),
        ("GITHUB_WORKFLOW_SHA", "f" * 40),
        ("GITHUB_REPOSITORY", "ydb-platform/nbs"),
    ],
)
def test_denies_direct_dispatch_rerun_or_wrong_release(field, value):
    event, env = dispatch()
    env[field] = value
    with pytest.raises(ValueError):
        APP.validate(event, env)


@pytest.mark.parametrize(
    "allowed,requested,accepted",
    [
        ("ydb-platform/nbs", "ydb-platform/nbs", True),
        ("ydb-platform/nbs", "nbs-org/nbs", False),
        ("nbs-org/nbs", "nbs-org/nbs", True),
        ("nbs-org/nbs", "ydb-platform/nbs", False),
        ("elsewhere/nbs", "elsewhere/nbs", False),
    ],
)
def test_dispatch_uses_only_the_workflow_configured_source(
    allowed, requested, accepted
):
    event, env = dispatch()
    env["APP_SOURCE_REPOSITORY"] = allowed
    event["inputs"]["source_repository"] = requested
    if accepted:
        assert APP.validate(event, env)["profiles"] == ["build-test", "pre-commit"]
    else:
        with pytest.raises(ValueError, match="unauthorized dispatch context"):
            APP.validate(event, env)


@pytest.mark.parametrize("profile", ["workflow-validation", "vscode-extension"])
def test_target_pr_dispatch_selects_its_own_check_without_building_nbs(
    tmp_path, monkeypatch, profile
):
    event, env = dispatch()
    event["inputs"]["source_repository"] = "nbs-org/.github"
    event["inputs"]["plan"] = json.dumps(
        dict(
            profiles=[profile],
            components=[],
            sanitizers=[],
            large_tests=False,
            arm64=False,
        )
    )
    env["APP_MANAGES_TARGET_PRS"] = "true"
    env["APP_TARGET_PROFILE"] = profile
    env["APP_SOURCE_REPOSITORY"] = "nbs-org/nbs"
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(event))
    output_file = tmp_path / "output"
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))

    APP.main()

    outputs = dict(line.split("=", 1) for line in output_file.read_text().splitlines())
    assert outputs[profile] == "true"
    assert all(outputs[other] == "false" for other in APP.TARGET_PROFILES - {profile})
    assert outputs["build-test"] == outputs["pre-commit"] == "false"
    assert json.loads(outputs["matrix"]) == {"include": []}


@pytest.mark.parametrize(
    "enabled,override",
    [
        (False, {}),
        (True, {"profiles": ["workflow-validation"]}),
        (True, {"profiles": ["workflow-validation", "vscode-extension"]}),
        (True, {"profiles": ["vscode-extension", "build-test"]}),
        (True, {"components": ["tasks"]}),
        (True, {"large_tests": True}),
        (True, {"rebase": True}),
    ],
)
def test_target_pr_dispatch_requires_opt_in_and_rejects_nbs_work(enabled, override):
    event, env = dispatch()
    event["inputs"]["source_repository"] = "nbs-org/.github"
    plan = {
        "profiles": ["vscode-extension"],
        "components": [],
        "sanitizers": [],
        "large_tests": False,
        "arm64": False,
    }
    event["inputs"]["plan"] = json.dumps(plan | override)
    env["APP_MANAGES_TARGET_PRS"] = str(enabled).lower()
    env["APP_TARGET_PROFILE"] = "vscode-extension"
    with pytest.raises(ValueError):
        APP.validate(event, env)


def test_nbs_pr_cannot_dispatch_target_only_extension_profile():
    event, env = dispatch()
    plan = json.loads(event["inputs"]["plan"])
    plan["profiles"] = ["vscode-extension"]
    event["inputs"]["plan"] = json.dumps(plan)
    with pytest.raises(ValueError, match="unsupported NBS PR profile"):
        APP.validate(event, env)


def test_standalone_extension_workflow_rejects_nbs_prs():
    event, env = dispatch()
    env["APP_TARGET_PROFILE"] = "vscode-extension"
    with pytest.raises(ValueError, match="unauthorized dispatch context"):
        APP.validate(event, env)


@pytest.mark.parametrize(
    "override",
    [
        {"components": ["cloud/../../command"]},
        {"profiles": ["unknown"]},
        {"profiles": ["build-test", "build-test"]},
        {"sanitizers": ["asan", "asan"]},
        {"arm64": "true"},
        {"rebase": "true"},
        {"rebase_base_sha": "f" * 40},
        {"large_tests": 1},
        {"shell": "echo command"},
    ],
)
def test_plan_cannot_supply_code_or_unbounded_options(override):
    event, env = dispatch()
    plan = json.loads(event["inputs"]["plan"])
    plan.update(override)
    event["inputs"]["plan"] = json.dumps(plan)
    with pytest.raises(ValueError):
        APP.validate(event, env)


def test_matrix_bound_and_empty_sanitizer_targets():
    event, env = dispatch()
    plan = APP.validate(event, env)
    plan.update(components=[], sanitizers=["asan", "tsan", "msan", "ubsan"])
    assert len(APP.matrix(plan, event["inputs"]["base_sha"])["include"]) == 6
    tasks = copy.deepcopy(plan)
    tasks["components"] = ["tasks"]
    assert len(APP.matrix(tasks, event["inputs"]["base_sha"])["include"]) == 2


def test_rebase_uses_the_approved_base_for_every_workload():
    event, env = dispatch()
    plan = json.loads(event["inputs"]["plan"])
    plan["rebase"] = True
    event["inputs"]["plan"] = json.dumps(plan)
    plan = APP.validate(event, env)
    rows = APP.matrix(plan, event["inputs"]["base_sha"])["include"]
    assert len(rows) == 3
    assert {row["rebase_base_sha"] for row in rows} == {event["inputs"]["base_sha"]}


def test_split_uses_upstream_groups_and_separate_artifact_components():
    event, env = dispatch()
    plan = APP.validate(event, env)
    plan.update(
        components=[], sanitizers=["asan", "tsan", "msan", "ubsan"], rebase=True
    )
    base = event["inputs"]["base_sha"]
    rows = APP.matrix(plan, base, split_runners=True)["include"]

    assert len(rows) == 9
    by_component = {row["component"]: row for row in rows if row["component"]}
    assert set(by_component) == {
        "tasks_storage_fastshard",
        "blockstore",
        "disk_manager",
        "filestore",
    }
    grouped = by_component["tasks_storage_fastshard"]
    assert grouped["test_target"] == "cloud/tasks/,cloud/storage/,cloud/fastshard/"
    assert grouped["build_preset"] == "relwithdebinfo"
    assert all(row["rebase_base_sha"] == base for row in rows)
    assert all(not row["component"] for row in rows[4:])
    assert rows[-1]["run_tests"] is False
    assert len(APP.matrix(plan, base)["include"]) == 6


def test_split_allows_five_standard_groups_without_storage():
    event, env = dispatch()
    plan = APP.validate(event, env)
    plan.update(
        components=["blockstore", "disk_manager", "fastshard", "filestore", "tasks"],
        sanitizers=["asan", "tsan", "msan", "ubsan"],
    )
    rows = APP.matrix(plan, event["inputs"]["base_sha"], split_runners=True)["include"]
    assert len(rows) == 10
    assert {row["component"] for row in rows if row["component"]} == set(
        plan["components"]
    )
