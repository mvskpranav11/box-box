"""Screen capture: grab the monitor under the cursor with mss, map selections to pixels.

Coordinates:
- "logical" = Qt points (what the overlay and mouse use), relative to the captured screen.
- "image" = pixels of the captured image. image = logical * scale (scale 2.0 on Retina,
  1.25 on a 125% Windows display). Scale is measured from the image, not trusted from Qt.
"""

from __future__ import annotations

import logging
import math
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

MIN_BOX_SIZE = 20  # logical px; smaller boxes are ignored
DEBUG_DIR = Path(__file__).resolve().parent / "debug"
SCREEN_RECORDING_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
)


@dataclass(frozen=True)
class Rect:
    """Integer rectangle: top-left (x, y), width w, height h."""

    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h


@dataclass(frozen=True)
class Capture:
    """A frozen screenshot of one monitor."""

    image: Image.Image  # RGB, physical pixels
    screen: Rect  # the screen's logical geometry (Qt coordinates)
    scale: float  # image pixels per logical point
    taken_at: datetime

    @property
    def logical_size(self) -> tuple[int, int]:
        return self.screen.w, self.screen.h


# ---------- pure geometry ----------

def normalize_rect(x1: float, y1: float, x2: float, y2: float) -> Rect:
    """Rectangle from two drag corners, in any drag direction."""
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    return Rect(round(left), round(top), round(right - left), round(bottom - top))


def is_big_enough(rect: Rect, min_size: int = MIN_BOX_SIZE) -> bool:
    """True if the box is at least min_size x min_size logical px."""
    return rect.w >= min_size and rect.h >= min_size


def to_image_rect(rect: Rect, scale: float, image_size: tuple[int, int]) -> Rect:
    """Map a logical rect (relative to the screen) to image pixels, rounding outward and clamping."""
    width, height = image_size
    left = max(0, math.floor(rect.x * scale + 1e-6))
    top = max(0, math.floor(rect.y * scale + 1e-6))
    right = min(width, math.ceil(rect.right * scale - 1e-6))
    bottom = min(height, math.ceil(rect.bottom * scale - 1e-6))
    return Rect(left, top, max(0, right - left), max(0, bottom - top))


def measured_scale(image_size: tuple[int, int], screen: Rect) -> float:
    """Image pixels per logical point, from the real image width."""
    return image_size[0] / screen.w if screen.w else 1.0


def match_monitor(monitors: Sequence[dict[str, int]], screen: Rect, dpr: float) -> dict[str, int]:
    """Pick the mss monitor that corresponds to a Qt screen.

    mss reports points on macOS and physical pixels on Windows; Qt keeps a screen's native
    top-left but scales its size. So we try size at 1x and at dpr, and position at both,
    and take the closest. `monitors` is mss's list (index 0 is the virtual all-screens box).
    """
    real = list(monitors[1:]) or list(monitors)
    best, best_score = real[0], math.inf
    for mon in real:
        for size_factor in {1.0, dpr}:
            dw = abs(mon["width"] - screen.w * size_factor)
            dh = abs(mon["height"] - screen.h * size_factor)
            if dw > 2 or dh > 2:
                continue
            pos = min(
                abs(mon["left"] - screen.x * f) + abs(mon["top"] - screen.y * f) for f in {1.0, dpr}
            )
            if pos < best_score:
                best, best_score = mon, pos
    if best_score is math.inf:
        log.warning("No monitor matched screen %s exactly; using closest position", screen)
        best = min(real, key=lambda m: abs(m["left"] - screen.x) + abs(m["top"] - screen.y))
    return best


# ---------- capture ----------

def enable_native_resolution() -> bool:
    """macOS: make mss capture Retina displays at full pixel density (it defaults to 1x).

    mss reads `mss.darwin.IMAGE_OPTIONS` on each grab, so clearing the nominal-resolution
    flag is enough. Returns True if the flag was changed. No-op on other OSes.
    """
    if sys.platform != "darwin":
        return False
    import mss.darwin as mss_darwin

    flag = mss_darwin.kCGWindowImageNominalResolution
    if not mss_darwin.IMAGE_OPTIONS & flag:
        return False
    mss_darwin.IMAGE_OPTIONS &= ~flag
    return True


def grab_monitor(monitor: dict[str, int]) -> Image.Image:
    """Screenshot one mss monitor as an RGB Pillow image."""
    import mss

    with mss.MSS() as sct:
        shot = sct.grab(monitor)
    return Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX").copy()


def list_monitors() -> list[dict[str, int]]:
    """mss monitor list (index 0 = all screens)."""
    import mss

    with mss.MSS() as sct:
        return list(sct.monitors)


def capture_screen(screen: Rect, dpr: float) -> Capture:
    """Capture the monitor matching the given Qt screen geometry."""
    start = time.perf_counter()
    monitor = match_monitor(list_monitors(), screen, dpr)
    image = grab_monitor(monitor)
    scale = measured_scale(image.size, screen)
    log.info("Captured %dx%d px (scale %.2f) in %.0f ms",
             image.width, image.height, scale, (time.perf_counter() - start) * 1000)
    return Capture(image=image, screen=screen, scale=scale, taken_at=datetime.now())


def crop(capture: Capture, rect: Rect | None) -> Image.Image:
    """Crop a logical rect (relative to the screen) from the capture; None = whole screen."""
    if rect is None:
        return capture.image.copy()
    r = to_image_rect(rect, capture.scale, capture.image.size)
    return capture.image.crop((r.x, r.y, r.right, r.bottom))


def save_debug(capture: Capture, rect: Rect | None, folder: Path = DEBUG_DIR) -> tuple[Path, Path]:
    """Save `<time>_full.png` (box outlined in red) and `<time>_crop.png`. Returns both paths."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = capture.taken_at.strftime("%Y%m%d_%H%M%S_%f")
    full = capture.image.copy()
    if rect is not None:
        r = to_image_rect(rect, capture.scale, full.size)
        width = max(2, round(2 * capture.scale))
        ImageDraw.Draw(full).rectangle((r.x, r.y, r.right - 1, r.bottom - 1), outline="red", width=width)
    full_path, crop_path = folder / f"{stem}_full.png", folder / f"{stem}_crop.png"
    full.save(full_path)
    crop(capture, rect).save(crop_path)
    return full_path, crop_path


# ---------- macOS Screen Recording permission ----------

def has_screen_capture_permission() -> bool:
    """macOS: True if Screen Recording is allowed. Always True elsewhere."""
    if sys.platform != "darwin":
        return True
    try:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:  # noqa: BLE001 - if we can't tell, try capturing anyway
        log.warning("Could not check Screen Recording permission")
        return True


def request_screen_capture_permission() -> None:
    """macOS: ask the system to show its Screen Recording prompt (first time only)."""
    if sys.platform != "darwin":
        return
    try:
        import Quartz

        Quartz.CGRequestScreenCaptureAccess()
    except Exception:  # noqa: BLE001
        log.warning("Could not request Screen Recording permission")


def pil_to_bytes_rgb(image: Image.Image) -> tuple[bytes, int, int]:
    """Raw RGB bytes plus size, for building a QImage."""
    rgb: Any = image if image.mode == "RGB" else image.convert("RGB")
    return rgb.tobytes("raw", "RGB"), rgb.width, rgb.height
