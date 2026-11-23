"""Image preparation helpers (pure functions, no Qt)."""

from __future__ import annotations

import io

from PIL import Image

from capture import Capture, Rect, crop

PAD_FRACTION = 0.15
MAX_VISION_SIDE = 1280


def pad_rect(rect: Rect, bounds: tuple[int, int], fraction: float = PAD_FRACTION) -> Rect:
    """Grow `rect` by `fraction` of its size on every side, clamped to (0, 0, *bounds)."""
    width, height = bounds
    dx, dy = round(rect.w * fraction), round(rect.h * fraction)
    left, top = max(0, rect.x - dx), max(0, rect.y - dy)
    right, bottom = min(width, rect.right + dx), min(height, rect.bottom + dy)
    return Rect(left, top, max(0, right - left), max(0, bottom - top))


def downscale_max(image: Image.Image, max_side: int = MAX_VISION_SIDE) -> Image.Image:
    """Shrink so the longest side is at most `max_side` (never enlarges)."""
    longest = max(image.size)
    if longest <= max_side:
        return image
    factor = max_side / longest
    size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
    return image.resize(size, Image.Resampling.LANCZOS)


def to_png_bytes(image: Image.Image) -> bytes:
    """Encode as PNG."""
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def vision_image(capture: Capture, rect: Rect | None) -> Image.Image:
    """Image for the vision model: padded box crop, or the full screen; max 1280 px."""
    if rect is None:
        return downscale_max(capture.image)
    padded = pad_rect(rect, capture.logical_size)
    return downscale_max(crop(capture, padded))
