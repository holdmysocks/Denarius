"""Receipt image validation, normalisation, on-disk storage and local OCR.

Uploads are never trusted: the type is decided by sniffing the bytes (not the
client's Content-Type or filename), the image is fully decoded and re-encoded
as JPEG (which drops EXIF/GPS metadata and anything hidden after the image
data), large photos are downscaled, and the file is written under a
server-generated name. OCR runs in this container with Tesseract; nothing
leaves the server.
"""

import io
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import get_settings

logger = logging.getLogger(__name__)

try:  # HEIC/HEIF (iPhone camera default) needs the optional pillow-heif plugin.
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIC_SUPPORTED = True
except Exception:  # pragma: no cover - depends on the installed wheels
    HEIC_SUPPORTED = False

STORED_CONTENT_TYPE = "image/jpeg"
MAX_DIMENSION = 2000
JPEG_QUALITY = 85
# Refuse to decode absurd images (decompression bombs). 50 MP comfortably
# covers phone cameras.
MAX_PIXELS = 50_000_000
OCR_TIMEOUT_SECONDS = 45

_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}
# Pillow format name each sniffed type must decode as.
_PIL_FORMATS = {
    "image/jpeg": {"JPEG", "MPO"},
    "image/png": {"PNG"},
    "image/webp": {"WEBP"},
    "image/heic": {"HEIF"},
}


class ReceiptValidationError(Exception):
    """An upload was rejected; ``status_code`` is the HTTP status to return."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class ProcessedImage:
    data: bytes
    width: int
    height: int
    source_type: str


def sniff_image_type(data: bytes) -> str | None:
    """Identify an image from its magic bytes; ``None`` for anything else."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS:
        return "image/heic"
    return None


def process_image(data: bytes, max_bytes: int | None = None) -> ProcessedImage:
    """Validate an uploaded image and return a clean, downscaled JPEG."""
    if not data:
        raise ReceiptValidationError(400, "The uploaded file is empty.")
    if max_bytes is not None and len(data) > max_bytes:
        raise ReceiptValidationError(
            413, f"Receipt images can be at most {max_bytes // (1024 * 1024)} MB."
        )

    source_type = sniff_image_type(data)
    if source_type is None:
        raise ReceiptValidationError(
            415, "Unsupported file type. Upload a JPEG, PNG, WebP or HEIC photo."
        )
    if source_type == "image/heic" and not HEIC_SUPPORTED:
        raise ReceiptValidationError(
            415, "HEIC photos are not supported on this server. Upload a JPEG or PNG."
        )

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in _PIL_FORMATS[source_type]:
                raise ReceiptValidationError(415, "The file contents do not match an image type.")
            if image.width * image.height > MAX_PIXELS:
                raise ReceiptValidationError(413, "The image resolution is too large.")
            image.load()
            # Apply the camera orientation before the EXIF block is discarded.
            image = ImageOps.exif_transpose(image)
            if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                flattened = Image.new("RGB", rgba.size, (255, 255, 255))
                flattened.paste(rgba, mask=rgba.getchannel("A"))
                image = flattened
            else:
                image = image.convert("RGB")
            image.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            # No exif=/icc_profile= arguments: the re-encoded file has no metadata.
            image.save(output, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            return ProcessedImage(
                data=output.getvalue(),
                width=image.width,
                height=image.height,
                source_type=source_type,
            )
    except ReceiptValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ReceiptValidationError(413, "The image resolution is too large.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ReceiptValidationError(400, "The image could not be read. It may be corrupted.") from exc


def receipts_dir() -> Path:
    return Path(get_settings().RECEIPTS_DIR)


def new_stored_filename() -> str:
    return f"{uuid.uuid4().hex}.jpg"


def stored_path(stored_filename: str) -> Path:
    """Resolve a stored filename, refusing anything that is not a bare name."""
    # Check both separators explicitly: on Linux a backslash is an ordinary
    # filename character, so Path().name alone would let "..\x.jpg" through.
    if (
        "/" in stored_filename
        or "\\" in stored_filename
        or Path(stored_filename).name != stored_filename
        or stored_filename in ("", ".", "..")
    ):
        raise ValueError("Invalid stored filename")
    return receipts_dir() / stored_filename


def save_file(stored_filename: str, data: bytes) -> None:
    path = stored_path(stored_filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        with open(temporary, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def delete_file(stored_filename: str) -> None:
    try:
        stored_path(stored_filename).unlink(missing_ok=True)
    except (OSError, ValueError):
        logger.warning("Could not remove receipt file %s", stored_filename, exc_info=True)


def run_ocr(jpeg_data: bytes) -> str | None:
    """Read text from a receipt with local Tesseract.

    Returns ``None`` when OCR is unavailable or fails, so an upload still
    succeeds and the user fills the form in by hand.
    """
    try:
        import pytesseract
    except ImportError:
        logger.warning("pytesseract is not installed; receipt OCR is disabled")
        return None

    try:
        with Image.open(io.BytesIO(jpeg_data)) as image:
            prepared = ImageOps.autocontrast(ImageOps.grayscale(image))
            # Tesseract is most accurate when capital letters are ~30 px tall;
            # small images (screenshots, thumbnails) benefit from upscaling.
            if max(prepared.size) < 1200:
                prepared = prepared.resize(
                    (prepared.width * 2, prepared.height * 2), Image.Resampling.LANCZOS
                )
            return pytesseract.image_to_string(
                prepared,
                lang=get_settings().RECEIPT_OCR_LANGUAGES,
                # PSM 4: a single column of text of variable sizes — a receipt.
                config="--psm 4",
                timeout=OCR_TIMEOUT_SECONDS,
            )
    except Exception:
        # TesseractNotFoundError, a missing language pack, a timeout...
        logger.warning("Receipt OCR failed", exc_info=True)
        return None
