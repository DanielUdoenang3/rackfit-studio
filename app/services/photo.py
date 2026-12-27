"""
Photo and garment picture cleaning (Rule 2: redraw every photo).

The browser already cleans the photo, but anyone can send a request without the browser.
Open the file, check it, and draw it again as a new JPEG. That removes the location and
anything else hidden in it. Never keep the photo (Rule 3): it lives in memory for the
length of one request only.
"""
from io import BytesIO

from PIL import Image, ImageOps

from app.utils.failures import Failure

MAX_UPLOAD_BYTES = 4 * 1024 * 1024      # 4,194,304 bytes
MAX_PIXELS = 40_000_000                 # Refuse decompression bombs before decoding
MIN_EDGE = 320
MAX_EDGE = 2048

MAX_GARMENT_BYTES = 10 * 1024 * 1024

Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def _flatten_on_white(source: Image.Image) -> Image.Image:
    upright = ImageOps.exif_transpose(source).convert("RGBA")
    page = Image.new("RGB", upright.size, "white")
    page.paste(upright, mask=upright.getchannel("A"))
    return page


def clean_photo(data: bytes) -> bytes:
    """Decodes and redraws a shopper photo, which leaves EXIF and location behind."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise Failure("IMAGE_TOO_LARGE")
    if not data:
        raise Failure("UNSUPPORTED_IMAGE")
    try:
        # Trust the decoder, never the file name or the declared type.
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as source:
            if source.width * source.height > MAX_PIXELS:
                raise Failure("UNSUPPORTED_IMAGE")
            if min(source.size) < MIN_EDGE:
                raise Failure("IMAGE_TOO_SMALL")
            page = _flatten_on_white(source)
            page.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
            output = BytesIO()
            page.save(output, "JPEG", quality=88)
    except Failure:
        raise
    except Exception as error:
        raise Failure("UNSUPPORTED_IMAGE") from error
    return output.getvalue()


def prepare_garment(data: bytes) -> bytes:
    """
    Garment pictures have transparent backgrounds, so place them on white before they go to
    Clothsy. Returned as a JPEG, which Clothsy accepts.
    """
    with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
        page = _flatten_on_white(source)
        page.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
        output = BytesIO()
        page.save(output, "JPEG", quality=92)
    return output.getvalue()


def check_garment_upload(data: bytes) -> str:
    """Validates an admin's garment picture upload. Returns its real format (png, jpeg, webp)."""
    if not data:
        raise ValueError("The file is empty.")
    if len(data) > MAX_GARMENT_BYTES:
        raise ValueError("The garment picture is over 10 MB.")
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            image.verify()
            fmt = (image.format or "").lower()
    except Exception as error:
        raise ValueError("That file could not be read as a PNG, JPEG or WebP picture.") from error
    with Image.open(BytesIO(data)) as image:
        if min(image.size) < MIN_EDGE:
            raise ValueError(f"The garment picture must be at least {MIN_EDGE} pixels on each side.")
    return fmt


def clean_artwork(data: bytes) -> bytes:
    """
    Redraws a picture from the tee designer as a new PNG, keeping its transparency. Whatever was
    hidden in the file is left behind, and anything that is not really a picture is refused.
    """
    if not data:
        raise ValueError("The picture is empty.")
    if len(data) > MAX_GARMENT_BYTES:
        raise ValueError("The picture is over 10 MB.")
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ValueError("The picture is too large.")
            page = ImageOps.exif_transpose(source).convert("RGBA")
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("That file could not be read as a PNG, JPEG or WebP picture.") from error
    if min(page.size) < MIN_EDGE:
        raise ValueError(f"The picture must be at least {MIN_EDGE} pixels on each side.")
    page.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    output = BytesIO()
    clean = Image.new("RGBA", page.size)
    clean.paste(page)
    clean.save(output, "PNG")
    return output.getvalue()
