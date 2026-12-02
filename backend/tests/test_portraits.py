from io import BytesIO

import pytest
from PIL import Image

from app.campaign import portraits
from app.campaign.portraits import Owner, PrimaryPortrait, portraits_router, store_portrait
from app.i18n import AppError


WORLD = "mondo-senza-nome"
LIA = Owner(WORLD, "characters", "lia")


def png(color: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (40, 60), color).save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def routes(project):
    return {
        (method, route.path.partition("/portraits")[2]): route.endpoint
        for route in portraits_router(project, "characters").routes
        for method in route.methods
    }


def test_the_same_image_is_stored_once(project):
    _, created = store_portrait(project, LIA, png("red"))
    gallery, created_again = store_portrait(project, LIA, png("red"))

    assert (created, created_again, len(gallery.images)) == (True, False, 1)
    assert gallery.primary == gallery.images[0].name


@pytest.mark.parametrize("data", [b"", b"not an image", png("red")[:40]])
def test_a_file_that_is_not_an_image_is_refused(project, data):
    with pytest.raises(AppError) as raised:
        store_portrait(project, LIA, data)

    assert raised.value.key == "error.portrait.invalid_image"


def test_an_image_with_too_many_pixels_is_refused(project, monkeypatch):
    monkeypatch.setattr(portraits, "MAX_PIXELS", 100)

    with pytest.raises(AppError) as raised:
        store_portrait(project, LIA, png("red"))

    assert raised.value.key == "error.portrait.too_many_pixels"


def test_removing_the_primary_portrait_keeps_a_copy_and_picks_another(project, routes):
    store_portrait(project, LIA, png("red"))
    gallery, _ = store_portrait(project, LIA, png("blue"))
    first, second = [image.name for image in gallery.images]
    assert routes["PUT", "/primary"](WORLD, "lia", PrimaryPortrait(name=second)).primary == second

    left = routes["DELETE", "/{name}"](WORLD, "lia", second)

    assert ([image.name for image in left.images], left.primary) == ([first], first)
    assert (LIA.local_dir(project.root, "removed-portraits") / second).is_file()


@pytest.mark.parametrize("name", ["../card.md", ".hidden.png", "missing.png"])
def test_only_images_of_the_gallery_are_served(project, routes, name):
    store_portrait(project, LIA, png("red"))

    with pytest.raises(AppError) as raised:
        routes["GET", "/{name}"](WORLD, "lia", name)

    assert raised.value.key == "error.portrait.not_found"
