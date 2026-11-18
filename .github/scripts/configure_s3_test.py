import os
from pathlib import Path
import subprocess
import sys

import boto3
import pytest

from .configure_s3 import configure


@pytest.fixture
def provisioned(tmp_path):
    credentials = tmp_path / "provisioned-aws"
    credentials.write_text(
        "[default]\naws_access_key_id = per-vm-test-key\n"
        "aws_secret_access_key = per-vm-test-secret\n"
    )
    credentials.chmod(0o600)
    return {
        "AWS_SHARED_CREDENTIALS_FILE": str(credentials),
        "AWS_REGION": "eu-north1",
        "AWS_ENDPOINT_URL_S3": "https://storage.eu-north1.nebius.cloud",
        "RUNNER_TEMP": str(tmp_path),
    }


def test_sdk_uses_provisioned_file_and_endpoint_without_copying_secrets(
    provisioned, monkeypatch
):
    original = Path(provisioned["AWS_SHARED_CREDENTIALS_FILE"]).read_bytes()
    for key in list(os.environ):
        if key.startswith("AWS_"):
            monkeypatch.delenv(key)
    for key, value in provisioned.items():
        monkeypatch.setenv(key, value)
    config = Path(configure(provisioned))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(config))
    session = boto3.Session()
    credentials = session.get_credentials()
    assert credentials.access_key == "per-vm-test-key"
    assert credentials.secret_key == "per-vm-test-secret"
    assert credentials.method == "shared-credentials-file"
    assert session.client("s3").meta.endpoint_url == provisioned["AWS_ENDPOINT_URL_S3"]
    assert config.stat().st_mode & 0o777 == 0o600
    assert "per-vm-test" not in config.read_text()
    assert Path(provisioned["AWS_SHARED_CREDENTIALS_FILE"]).read_bytes() == original


@pytest.mark.parametrize(
    "overrides",
    [
        {"AWS_SHARED_CREDENTIALS_FILE": ""},
        {"AWS_ACCESS_KEY_ID": "legacy"},
        {"AWS_SECRET_ACCESS_KEY": "legacy-secret"},
        {"AWS_SESSION_TOKEN": "legacy-token"},
        {"AWS_PROFILE": "legacy"},
        {"AWS_REGION": ""},
        {"AWS_ENDPOINT_URL_S3": "http://storage.invalid"},
        {"S3_ENDPOINT": "https://other-storage.invalid"},
        {"S3_REGION": "other-region"},
    ],
)
def test_configuration_errors_do_not_fall_back_to_other_credentials(
    provisioned, overrides
):
    with pytest.raises(ValueError):
        configure({**provisioned, **overrides})
    assert not list(Path(provisioned["RUNNER_TEMP"]).glob("scaleset-aws-*"))


def test_world_readable_credentials_are_rejected(provisioned):
    Path(provisioned["AWS_SHARED_CREDENTIALS_FILE"]).chmod(0o644)
    with pytest.raises(ValueError, match="private regular file"):
        configure(provisioned)


def test_malformed_credentials_never_reach_error_output(provisioned):
    secret = "sensitive-malformed-credential-line"
    Path(provisioned["AWS_SHARED_CREDENTIALS_FILE"]).write_text(secret)
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("configure_s3.py"))],
        env=provisioned,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1
    assert secret not in result.stdout + result.stderr
    assert "Cannot read controller-provisioned" in result.stderr


def test_cli_exports_only_nonsecret_config_path(provisioned, tmp_path):
    output = tmp_path / "github-env"
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("configure_s3.py"))],
        env={**provisioned, "GITHUB_ENV": str(output)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0
    assert result.stdout == result.stderr == ""
    assert output.read_text().startswith("AWS_CONFIG_FILE=")
    assert "per-vm-test" not in output.read_text()
