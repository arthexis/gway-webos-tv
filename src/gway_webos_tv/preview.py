"""Fit a native TV frame into Watchtower's single-image response."""

from io import BytesIO

from PIL import Image

from .state import TVError

MAX_JPEG = 140_000


def jpeg_preview(data: bytes) -> bytes:
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as frame:
            if frame.width * frame.height > 4096 * 2160:
                raise TVError("TV frame exceeds preview dimensions.")
            frame.load()
            if frame.format == "JPEG" and len(data) <= MAX_JPEG:
                return data
            frame.thumbnail((1920, 1080))
            rgb = frame.convert("RGB")
            for width in (1920, 1280, 960, 640, 480):
                rgb.thumbnail((width, width))
                for quality in (88, 70, 50):
                    output = BytesIO()
                    rgb.save(output, "JPEG", quality=quality)
                    if output.tell() <= MAX_JPEG:
                        return output.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise TVError("Invalid TV frame.") from None
    raise TVError("TV frame exceeds preview size.")
