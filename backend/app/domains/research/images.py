"""Photo intake. Uploads are untrusted: each is decoded and drawn again, and only the result is
stored.

That removes EXIF data (which holds GPS positions), anything hidden in the file, and files that only pretend
to be images. The original is never kept, so there is nothing to quarantine.
"""

import io
import warnings
from typing import NamedTuple

from PIL import Image, ImageOps

from app.core.errors import Unprocessable

MAX_PIXELS = 40_000_000
MAX_SIDE = 1600
THUMBNAIL_SIDE = 320


class Photo(NamedTuple):
    content: bytes
    thumbnail: bytes
    width: int
    height: int


def _jpeg(image: Image.Image, quality: int) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


def clean(raw: bytes) -> Photo:
    invalid = Unprocessable(
        "This file is not a usable photo. Send a JPEG, PNG or WebP image", code="invalid_photo"
    )
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as source:
                # The size comes from the header, before any pixel is decoded.
                if source.width * source.height > MAX_PIXELS or min(source.size) < 16:
                    raise invalid
                source.draft("RGB", (MAX_SIDE, MAX_SIDE))
                image = ImageOps.exif_transpose(source).convert("RGB")
    except Unprocessable:
        raise
    except Exception as exc:  # Pillow raises many types for damaged files.
        raise invalid from exc
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    # A new image, so that no metadata of the source can be carried over.
    fresh = Image.new("RGB", image.size)
    fresh.paste(image)
    content = _jpeg(fresh, 80)
    small = fresh.copy()
    small.thumbnail((THUMBNAIL_SIDE, THUMBNAIL_SIDE))
    return Photo(content, _jpeg(small, 72), *fresh.size)
