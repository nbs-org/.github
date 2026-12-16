import asyncio
from types import SimpleNamespace

import pytest

from .nebius_manage_images import IMAGE_FAMILY, protected_images, prune_old_images


def test_protects_effective_profile_images_and_both_pins(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("""\
profile_defaults:
  parent_id: project-test
  image_id: promoted
profiles:
  light: &light
    image_id: light
  heavy:
    <<: *light
    image_id: heavy
""")
    assert protected_images(config, "project-test", "promoted", "previous") == {
        "promoted",
        "previous",
        "light",
        "heavy",
    }
    with pytest.raises(ValueError, match="pin changed"):
        protected_images(config, "project-test", "stale", "previous")
    with pytest.raises(ValueError, match="project"):
        protected_images(config, "project-other", "promoted", "previous")


def test_pruning_uses_the_heavy_project_and_pin(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("""\
profile_defaults:
  parent_id: project-light
  image_id: light-image
profiles:
  heavy:
    parent_id: project-heavy
    image_id: heavy-image
""")
    assert protected_images(config, "project-heavy", "heavy-image", "old-heavy", "heavy") == {
        "heavy-image",
        "old-heavy",
        "light-image",
    }
    with pytest.raises(ValueError, match="pin changed"):
        protected_images(config, "project-heavy", "light-image", "old-heavy", "heavy")


def make_image(
    image_id,
    *,
    created_at="",
    project_id="project-test",
    family=IMAGE_FAMILY,
    state="READY",
):
    return SimpleNamespace(
        metadata=SimpleNamespace(
            id=image_id, parent_id=project_id, created_at=created_at
        ),
        spec=SimpleNamespace(image_family=family),
        status=SimpleNamespace(state=SimpleNamespace(name=state)),
    )


class FakeImageService:
    def __init__(self, images, *, delete_success=True):
        self.images = images
        self.delete_success = delete_success
        self.deleted = []
        self.pages = []

    async def list(self, request):
        assert request.parent_id == "project-test"
        self.pages.append(request.page_token)
        if request.page_token:
            return SimpleNamespace(items=self.images[5:], next_page_token="")
        return SimpleNamespace(items=self.images[:5], next_page_token="next")

    async def delete(self, request):
        self.deleted.append(request.id)

        class Operation:
            async def wait(self, *, timeout):
                pass

            def successful(inner_self):
                return self.delete_success

        return Operation()


@pytest.mark.parametrize("current_family", [IMAGE_FAMILY, "upstream-family"])
def test_prune_keeps_current_previous_profile_pins_and_seven_newest(current_family):
    service = FakeImageService(
        [
            make_image("promoted", family=current_family),
            make_image("previous"),
            make_image("profile"),
            make_image("foreign", project_id="different-project"),
            make_image("upstream", family="upstream-family"),
            make_image("creating", state="CREATING"),
            make_image("old", created_at="2026-01-01"),
            *(
                make_image(f"retained-{i}", created_at=f"2026-01-{i + 2:02}")
                for i in range(7)
            ),
        ]
    )
    prune = prune_old_images(
        service, "project-test", "promoted", {"promoted", "previous", "profile"}
    )
    if current_family == IMAGE_FAMILY:
        asyncio.run(prune)
        assert service.deleted == ["old"]
    else:
        with pytest.raises(ValueError, match="promoted image must be ready"):
            asyncio.run(prune)
        assert service.deleted == []
    assert service.pages[-1] == "next"


def test_prune_reports_failed_deletion():
    service = FakeImageService(
        [
            make_image("promoted"),
            *(
                make_image(f"old-{i}", created_at=f"2026-01-{i + 1:02}")
                for i in range(8)
            ),
        ],
        delete_success=False,
    )
    with pytest.raises(RuntimeError, match="did not delete runner image old-0"):
        asyncio.run(prune_old_images(service, "project-test", "promoted", {"promoted"}))
