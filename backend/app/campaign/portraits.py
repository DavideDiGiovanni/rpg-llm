import json
import os
from dataclasses import dataclass
from functools import lru_cache
from glob import escape as glob_escape
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Lock
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel

from app.core.models import CardSource, LocationId, Slug
from app.core.storage import CAMPAIGNS, GALLERY_FOLDER, CastKind, Project, write_atomically
from app.i18n import AppError


MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 40_000_000
FORMATS = {"JPEG": (".jpg", ".jpeg"), "PNG": (".png",), "WEBP": (".webp",)}
MEDIA_TYPES = {format_name: f"image/{format_name.lower()}" for format_name in FORMATS}
FORMAT_BY_SUFFIX = {suffix: format_name for format_name, suffixes in FORMATS.items() for suffix in suffixes}
THUMBNAIL_SIZE = 160
# Whose images: the NPCs and the player characters, by slug, or the locations, by id.
GalleryKind = Literal["characters", "players", "locations"]


@dataclass(frozen=True)
class Owner:
    """Whose gallery it is: an NPC, a player character or a location of a world, or a person created in a campaign."""

    world: str
    kind: GalleryKind
    slug: str
    campaign: str | None = None

    @property
    def url(self) -> str:
        scope = f"campaigns/{self.campaign}" if self.campaign else f"worlds/{self.world}"
        return f"/api/{scope}/{self.kind}/{quote(self.slug)}/portraits"

    def local_dir(self, root: Path, purpose: str) -> Path:
        """The owner's folder in .local for the given purpose, such as thumbnails."""
        scope = Path(self.world) / CAMPAIGNS / self.campaign if self.campaign else Path(self.world)
        return root / ".local" / purpose / scope / self.kind / self.slug


def card_owner(project: Project, cards: CardSource, kind: CastKind, slug: str) -> Owner:
    """Whose gallery a card of the source shows: the world's card of the same id keeps the portraits; a person
    created in a campaign has them in the campaign."""
    if cards.campaign is None or project.card_path(CardSource(cards.world), kind, slug).is_file():
        return Owner(cards.world, kind, slug)
    return Owner(cards.world, kind, slug, cards.campaign)


class Portrait(BaseModel):
    name: str
    url: str


class Gallery(BaseModel):
    images: list[Portrait]
    primary: str | None


class PrimaryPortrait(BaseModel):
    name: str


def image_format(source: Path | BytesIO) -> str:
    try:
        with Image.open(source, formats=list(FORMATS)) as image:
            format_name = image.format
            if format_name not in FORMATS:
                raise ValueError("Unsupported image format")
            if image.width * image.height > MAX_PIXELS:
                raise AppError("error.portrait.too_many_pixels", status_code=413)
            if format_name == "PNG":
                image.verify()
            else:
                image.load()
        if format_name == "PNG":
            with Image.open(source, formats=["PNG"]) as image:
                image.load()
        return format_name
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise AppError("error.portrait.invalid_image", status_code=415) from error


@lru_cache(maxsize=128)
def matching_format(path: Path, _version: tuple[int, ...]) -> str | None:
    try:
        format_name = image_format(path)
    except AppError:
        return None
    return format_name if format_name == FORMAT_BY_SUFFIX[path.suffix.lower()] else None


def file_format(path: Path) -> str | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return matching_format(path, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def is_image_name(name: str) -> bool:
    return (
        bool(name)
        and not name.startswith(".")
        and name.isprintable()
        and "/" not in name
        and "\\" not in name
        and Path(name).suffix.lower() in FORMAT_BY_SUFFIX
    )


def image_path(folder: Path, name: str) -> Path:
    if not is_image_name(name):
        raise AppError("error.portrait.not_found", status_code=404)
    path = folder / name
    if path.is_symlink() or not path.is_file():
        raise AppError("error.portrait.not_found", status_code=404)
    return path


def owner_folder(project: Project, owner: Owner) -> Path | None:
    if owner.kind == "locations":
        return project.location_folder(owner.world, owner.slug)
    card = project.card_path(CardSource(owner.world, owner.campaign), owner.kind, owner.slug)
    return card.parent if card.is_file() and card.resolve() == card else None


def gallery_folder(project: Project, owner: Owner) -> Path:
    parent = owner_folder(project, owner)
    if parent is None or parent.resolve() != parent:
        raise AppError("error.portrait.owner_not_found", status_code=404)
    folder = parent / GALLERY_FOLDER
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise AppError("error.portrait.folder_unavailable", status_code=409)
    return folder


def primary_name(metadata: Path) -> str | None:
    if metadata.is_symlink():
        return None
    try:
        data = json.loads(metadata.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = data.get("primary") if isinstance(data, dict) else None
    return name if isinstance(name, str) else None


def read_gallery(folder: Path, owner: Owner) -> Gallery:
    paths = sorted(folder.glob("*"), key=lambda path: (path.name.casefold(), path.name))
    names = []
    for path in paths:
        if not is_image_name(path.name) or path.is_symlink() or not path.is_file():
            continue
        if file_format(path):
            names.append(path.name)
    primary = primary_name(folder.parent / "portraits.json")
    if primary not in names:
        primary = names[0] if names else None
    return Gallery(
        images=[Portrait(name=name, url=f"{owner.url}/{quote(name, safe='')}") for name in names],
        primary=primary,
    )


def write_file(root: Path, data: bytes) -> Path:
    directory = root / ".local" / "portrait-writes"
    if directory.resolve() != directory:
        raise AppError("error.portrait.temporary_folder_unavailable", status_code=409)
    directory.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=directory, delete=False)  # noqa: SIM115
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
    return temporary


def same_portrait(path: Path, data: bytes) -> bool:
    try:
        return (
            not path.is_symlink()
            and path.is_file()
            and path.stat().st_size == len(data)
            and path.read_bytes() == data
        )
    except FileNotFoundError:
        return False


def store_portrait(project: Project, owner: Owner, data: bytes) -> tuple[Gallery, bool]:
    root = project.root
    format_name = image_format(BytesIO(data))
    extension = FORMATS[format_name][0]
    folder = gallery_folder(project, owner)
    folder.mkdir(exist_ok=True)
    destination = folder / f"{sha256(data).hexdigest()}{extension}"
    if same_portrait(destination, data) or any(
        path != destination
        and is_image_name(path.name)
        and FORMAT_BY_SUFFIX[path.suffix.lower()] == format_name
        and same_portrait(path, data)
        for path in folder.iterdir()
    ):
        return read_gallery(folder, owner), False

    temporary = write_file(root, data)
    created = True
    try:
        os.link(temporary, destination)
    except FileExistsError:
        if not same_portrait(destination, data):
            raise AppError("error.portrait.name_taken", status_code=409)
        created = False
    finally:
        temporary.unlink(missing_ok=True)
    return read_gallery(folder, owner), created


def archive_portrait(root: Path, owner: Owner, source: Path) -> None:
    archive = owner.local_dir(root, "removed-portraits")
    if archive.resolve() != archive:
        raise AppError("error.portrait.recovery_folder_unavailable", status_code=409)
    archive.mkdir(parents=True, exist_ok=True)
    destination = archive / source.name
    if destination.exists() or destination.is_symlink():
        archive = Path(mkdtemp(prefix="ritratto-", dir=archive))
        destination = archive / source.name
    try:
        source.rename(destination)
    except FileNotFoundError as error:
        raise AppError("error.portrait.not_found", status_code=404) from error


def save_primary(root: Path, metadata: Path, name: str | None) -> None:
    if metadata.is_symlink():
        raise AppError("error.portrait.primary_file_unavailable", status_code=409)
    temporary = write_file(root, (json.dumps({"primary": name}, ensure_ascii=False) + "\n").encode("utf-8"))
    try:
        temporary.replace(metadata)
    finally:
        temporary.unlink(missing_ok=True)


async def upload_bytes(request: Request) -> bytes:
    content_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0].strip().lower()
    if content_type not in (*MEDIA_TYPES.values(), "application/octet-stream"):
        raise AppError("error.portrait.invalid_image", status_code=415)
    content_length = request.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > MAX_UPLOAD_BYTES:
        raise AppError("error.portrait.too_large", status_code=413)
    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > MAX_UPLOAD_BYTES:
            raise AppError("error.portrait.too_large", status_code=413)
        buffer.extend(chunk)
    return bytes(buffer)


def thumbnail(root: Path, owner: Owner, source: Path) -> Path:
    """A small WebP copy of the portrait, cached in .local/thumbnails and rebuilt when the portrait changes."""
    info = source.stat()
    folder = owner.local_dir(root, "thumbnails")
    path = folder / f"{source.name}.{info.st_size}-{info.st_mtime_ns}.webp"
    if path.is_file():
        return path
    for stale in folder.glob(f"{glob_escape(source.name)}.*.webp"):
        stale.unlink(missing_ok=True)
    with Image.open(source) as original:
        image = original.convert("RGBA") if original.mode not in ("RGB", "RGBA") else original
        image.thumbnail((THUMBNAIL_SIZE, THUMBNAIL_SIZE))
        buffer = BytesIO()
        image.save(buffer, "WEBP", quality=80)
    write_atomically(root, path, buffer.getvalue())
    return path


def thumbnail_url(owner: Owner, name: str) -> str:
    return f"{owner.url}/{quote(name, safe='')}/thumbnail"


def portraits_router(project: Project, kind: GalleryKind, scope: Literal["worlds", "campaigns"] = "worlds") -> APIRouter:
    """The galleries of the NPCs, of the player characters or of the locations of each world.

    In the campaigns scope, the gallery of a person of the campaign: the world's for a copied card, its own for one
    created in the campaign.
    """
    root = project.root
    # A location id is a path, such as "valcrest/castello-reale".
    OwnerId = LocationId if kind == "locations" else Slug
    slug_part = "{slug:path}" if kind == "locations" else "{slug}"
    route = f"/api/{scope}/{{place}}/{kind}/{slug_part}/portraits"
    router = APIRouter()
    gallery_lock = Lock()

    def owner_of(place: Slug, slug: str) -> Owner:
        """The owner named by a route: place is the world, or the campaign in the campaigns scope."""
        if scope == "worlds":
            return Owner(place, kind, slug)
        assert kind != "locations"
        return card_owner(project, project.campaign(place).cards, kind, slug)

    @router.get(route)
    def gallery(place: Slug, slug: OwnerId) -> Gallery:
        owner = owner_of(place, slug)
        return read_gallery(gallery_folder(project, owner), owner)

    @router.post(route, status_code=status.HTTP_201_CREATED)
    async def upload(place: Slug, slug: OwnerId, request: Request, response: Response) -> Gallery:
        data = await upload_bytes(request)
        gallery, created = await run_in_threadpool(store_portrait, project, owner_of(place, slug), data)
        if not created:
            response.status_code = status.HTTP_200_OK
        return gallery

    @router.put(route + "/primary")
    def set_primary(place: Slug, slug: OwnerId, selection: PrimaryPortrait) -> Gallery:
        owner = owner_of(place, slug)
        with gallery_lock:
            folder = gallery_folder(project, owner)
            selected = image_path(folder, selection.name)
            if not file_format(selected):
                raise AppError("error.portrait.invalid_image", status_code=415)
            save_primary(root, folder.parent / "portraits.json", selected.name)
            return read_gallery(folder, owner)

    @router.delete(route + "/{name}")
    def remove(place: Slug, slug: OwnerId, name: str) -> Gallery:
        owner = owner_of(place, slug)
        with gallery_lock:
            folder = gallery_folder(project, owner)
            source = image_path(folder, name)
            if not file_format(source):
                raise AppError("error.portrait.not_found", status_code=404)
            metadata = folder.parent / "portraits.json"
            was_primary = primary_name(metadata) == name
            archive_portrait(root, owner, source)
            gallery = read_gallery(folder, owner)
            if was_primary:
                save_primary(root, metadata, gallery.primary)
            return gallery

    @router.get(route + "/{name}/thumbnail", response_class=FileResponse)
    def show_thumbnail(place: Slug, slug: OwnerId, name: str) -> FileResponse:
        owner = owner_of(place, slug)
        source = image_path(gallery_folder(project, owner), name)
        if not file_format(source):
            raise AppError("error.portrait.not_found", status_code=404)
        path = thumbnail(root, owner, source)
        return FileResponse(path, media_type="image/webp", headers={"X-Content-Type-Options": "nosniff"})

    @router.get(route + "/{name}", response_class=FileResponse)
    def show(place: Slug, slug: OwnerId, name: str) -> FileResponse:
        path = image_path(gallery_folder(project, owner_of(place, slug)), name)
        format_name = file_format(path)
        if not format_name:
            raise AppError("error.portrait.not_found", status_code=404)
        return FileResponse(path, media_type=MEDIA_TYPES[format_name], headers={"X-Content-Type-Options": "nosniff"})

    return router
