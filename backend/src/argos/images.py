"""Pictures attached to chat messages, for in-app MLX models that read images.

Kept under `data_dir/images` as `<id>.jpg`. An upload counts only if Pillow can decode
it as one of the accepted formats; it is then re-encoded as JPEG (EXIF, GPS and other
metadata dropped, at most MAX_SIDE pixels on its long side), so what is stored and later
shown to a model is always a plain picture this module wrote. Pictures never go to a
cloud model: only an in-app model that takes images is ever given them (runner.py)."""

import io
import re
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from argos import services

MAX_UPLOAD = 20 * 1024 * 1024  # bytes of one upload, before re-encoding
MAX_PIXELS = 40_000_000  # decoded size: a tiny file can claim a huge canvas
MAX_SIDE = 2048
MAX_PER_MESSAGE = 4
FORMATS = {"PNG", "JPEG", "WEBP", "GIF", "MPO"}  # MPO: an iPhone JPEG
_ID = re.compile(r"[0-9a-f]{32}")


def folder(data_dir: Path) -> Path:
    return data_dir / "images"


def path(data_dir: Path, image_id: str) -> Path:
    """The stored file of `image_id`; an id that is not one this module made is refused."""
    if not _ID.fullmatch(image_id):
        raise services.NotFoundError("no such image", "no_image")
    return folder(data_dir) / f"{image_id}.jpg"


def exists(data_dir: Path, image_id: str) -> bool:
    try:
        return path(data_dir, image_id).is_file()
    except services.NotFoundError:
        return False


def save(data_dir: Path, raw: bytes) -> str:
    """Checks and re-encodes an uploaded picture; returns its id."""
    if len(raw) > MAX_UPLOAD:
        raise services.InvalidError("the picture is too large", "image_too_large")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format not in FORMATS:
                raise services.InvalidError("not a supported picture", "image_type")
            if source.width * source.height > MAX_PIXELS:
                raise services.InvalidError("the picture is too large", "image_too_large")
            picture = ImageOps.exif_transpose(source)  # as the camera held it, then no EXIF
            picture.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            picture.convert("RGB").save(out, "JPEG", quality=88)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise services.InvalidError("not a supported picture", "image_type") from exc
    image_id = uuid.uuid4().hex
    target = path(data_dir, image_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    part.write_bytes(out.getvalue())
    part.replace(target)
    return image_id
