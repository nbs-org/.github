"""Prune runner images after a cluster-config promotion."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import yaml
from nebius.aio.cli_config import Config
from nebius.api.nebius.compute.v1 import (
    DeleteImageRequest,
    ImageServiceClient,
    ListImagesRequest,
)
from nebius.sdk import SDK

IMAGE_FAMILY = "ubuntu22.04-nbs-org-github-ci"


def protected_images(
    config_file: Path,
    project_id: str,
    image_id: str,
    previous_id: str,
    profile_name: str | None = None,
) -> set[str]:
    config = yaml.safe_load(config_file.read_text())
    defaults = config["profile_defaults"]
    selected = defaults.copy()
    if profile_name is not None:
        selected.update(config["profiles"][profile_name])
    if selected["parent_id"] != project_id or selected["image_id"] != image_id:
        raise ValueError(
            "The shared runner project or image pin changed before cleanup"
        )

    protected = {image_id, previous_id, defaults["image_id"]}
    for profile in config["profiles"].values():
        if profile.get("image_id"):
            protected.add(profile["image_id"])
    return protected


async def prune_old_images(
    service: ImageServiceClient, project_id: str, image_id: str, protected: set[str]
) -> None:
    request = ListImagesRequest(parent_id=project_id)
    ready_images = []
    while True:
        page = await service.list(request)
        ready_images.extend(
            image
            for image in page.items
            if image.metadata.parent_id == project_id
            and image.spec.image_family == IMAGE_FAMILY
            and image.status.state.name == "READY"
        )
        if not page.next_page_token:
            break
        request.page_token = page.next_page_token

    if not any(image.metadata.id == image_id for image in ready_images):
        raise ValueError(
            "The promoted image must be ready in the runner project and family"
        )

    candidates = sorted(
        (image for image in ready_images if image.metadata.id not in protected),
        key=lambda image: image.metadata.created_at,
        reverse=True,
    )
    for image in candidates[7:]:
        candidate_id = image.metadata.id
        operation = await service.delete(DeleteImageRequest(id=candidate_id))
        await operation.wait(timeout=120)
        if not operation.successful():
            raise RuntimeError(f"Nebius did not delete runner image {candidate_id}")
        print(f"Deleted runner image {candidate_id}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner-config", required=True, type=Path)
    parser.add_argument("--nebius-config", required=True, type=Path)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--previous-image-id", required=True)
    parser.add_argument("--profile")
    args = parser.parse_args()

    try:
        protected = protected_images(
            args.runner_config,
            args.project_id,
            args.image_id,
            args.previous_image_id,
            args.profile,
        )
    except ValueError as error:
        parser.error(str(error))

    sdk = SDK(config_reader=Config(config_file=str(args.nebius_config), no_env=True))
    asyncio.run(
        prune_old_images(
            ImageServiceClient(sdk), args.project_id, args.image_id, protected
        )
    )


if __name__ == "__main__":
    main()
