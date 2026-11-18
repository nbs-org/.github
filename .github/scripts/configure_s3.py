"""Validate controller-provisioned credentials without copying or printing them."""

import configparser
import os
from pathlib import Path
import stat
import sys
import tempfile
from urllib.parse import urlsplit


def configure(env):
    """Return a nonsecret AWS configuration path, preserving the credential file."""
    if (
        any(
            env.get(key)
            for key in (
                "AWS_ACCESS_KEY_ID",
                "AWS_SECRET_ACCESS_KEY",
                "AWS_SESSION_TOKEN",
            )
        )
        or env.get("AWS_PROFILE", "default") != "default"
    ):
        raise ValueError(
            "Static AWS environment credentials/profiles are not supported"
        )
    credential_path = env.get("AWS_SHARED_CREDENTIALS_FILE", "")
    if not credential_path:
        raise ValueError("Missing controller-provisioned AWS_SHARED_CREDENTIALS_FILE")
    try:
        path = Path(credential_path)
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode) or stat.S_IMODE(mode) & 0o077:
            raise ValueError(
                "Provisioned S3 credentials must be a private regular file"
            )
        credentials = configparser.ConfigParser(interpolation=None)
        with path.open() as stream:
            credentials.read_file(stream)
        if not all(
            credentials.get("default", key, fallback="").strip()
            for key in ("aws_access_key_id", "aws_secret_access_key")
        ):
            raise ValueError("Incomplete controller-provisioned S3 credentials")
    except (OSError, configparser.Error):
        # Parser errors can contain credential-bearing lines.
        raise ValueError("Cannot read controller-provisioned S3 credentials") from None

    endpoint = env.get("AWS_ENDPOINT_URL_S3", "")
    region = env.get("AWS_REGION", "")
    url = urlsplit(endpoint)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or any(char in endpoint + region for char in "\r\n")
        or not region
    ):
        raise ValueError("Missing or invalid controller S3 endpoint/region")
    if env.get("S3_ENDPOINT") and env["S3_ENDPOINT"].rstrip("/") != endpoint.rstrip(
        "/"
    ):
        raise ValueError(
            "Workflow S3 endpoint differs from the controller configuration"
        )
    if env.get("S3_REGION") and env["S3_REGION"] != region:
        raise ValueError("Workflow S3 region differs from the controller configuration")

    descriptor, config_path = tempfile.mkstemp(
        prefix="scaleset-aws-", dir=env["RUNNER_TEMP"]
    )
    with os.fdopen(descriptor, "w") as stream:
        stream.write(
            f"[default]\nregion = {region}\nendpoint_url = {endpoint}\n"
            "s3 =\n  max_concurrent_requests = 32\n"
            "  multipart_chunksize = 32MB\n  max_queue_size = 10240\n"
        )
    return config_path


def main():
    try:
        config_path = configure(os.environ)
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    with open(os.environ["GITHUB_ENV"], "a") as stream:
        stream.write(f"AWS_CONFIG_FILE={config_path}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
