from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).with_name("install_workflow_actions.sh").resolve()


@pytest.mark.parametrize("has_source_config", [True, False])
def test_separate_ci_checkout_replaces_actions_but_retains_source_config(
    tmp_path, has_source_config
):
    source = tmp_path / ".github"
    (source / "actions").mkdir(parents=True)
    (source / "actions/legacy-action").write_text("old runner provisioning")
    if has_source_config:
        (source / "config").mkdir()
        (source / "config/muted_ya.txt").write_text("source-specific muted test")
    ci = tmp_path / "trusted-actions/.github"
    for name in ("actions", "scripts", "config"):
        (ci / name).mkdir(parents=True)
    (ci / "actions/build").write_text("CI build action")
    (ci / "config/muted_ya.txt").write_text("stale CI mute list")
    (tmp_path / "ya").write_text("NBS source")
    subprocess.run(["bash", str(SCRIPT)], cwd=tmp_path, check=True, timeout=10)
    assert (source / "actions/build").read_text() == "CI build action"
    assert not (source / "actions/legacy-action").exists()
    assert (tmp_path / "ya").read_text() == "NBS source"
    if has_source_config:
        assert (
            source / "config/muted_ya.txt"
        ).read_text() == "source-specific muted test"
    else:
        assert not (source / "config/muted_ya.txt").exists()
    assert not (tmp_path / "trusted-actions").exists()


def test_missing_ci_checkout_leaves_source_untouched(tmp_path):
    (tmp_path / ".github").mkdir()
    sentinel = tmp_path / ".github/sentinel"
    sentinel.write_text("source config")
    result = subprocess.run(["bash", str(SCRIPT)], cwd=tmp_path, timeout=10)
    assert result.returncode != 0
    assert sentinel.read_text() == "source config"


@pytest.mark.parametrize("link", [".github", ".github/config", ".github/config/escape"])
def test_rejects_source_symlinks_without_changing_external_files(tmp_path, link):
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "sentinel"
    sentinel.write_text("unchanged")
    ci = tmp_path / "trusted-actions/.github"
    (ci / "actions").mkdir(parents=True)
    (ci / "scripts").mkdir()
    source_link = tmp_path / link
    source_link.parent.mkdir(parents=True, exist_ok=True)
    source_link.symlink_to(outside, target_is_directory=True)
    result = subprocess.run(["bash", str(SCRIPT)], cwd=tmp_path, timeout=10)
    assert result.returncode != 0
    assert sentinel.read_text() == "unchanged"
