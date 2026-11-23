import sys
from datetime import datetime

import pytest
from PIL import Image

import capture as cap
from capture import (
    Capture,
    Rect,
    crop,
    is_big_enough,
    match_monitor,
    measured_scale,
    normalize_rect,
    save_debug,
    to_image_rect,
)


def test_normalize_rect_any_direction():
    assert normalize_rect(10, 20, 110, 70) == Rect(10, 20, 100, 50)
    assert normalize_rect(110, 70, 10, 20) == Rect(10, 20, 100, 50)
    assert normalize_rect(110, 20, 10, 70) == Rect(10, 20, 100, 50)


@pytest.mark.parametrize("w,h,ok", [(20, 20, True), (19, 200, False), (200, 19, False), (0, 0, False)])
def test_min_box_size(w, h, ok):
    assert is_big_enough(Rect(0, 0, w, h)) is ok


@pytest.mark.parametrize("scale,expected", [
    (1.0, Rect(10, 20, 100, 50)),
    (2.0, Rect(20, 40, 200, 100)),
    (1.25, Rect(12, 25, 126, 63)),   # 12.5 -> 12 (floor), 137.5 -> 138 (ceil)
    (1.5, Rect(15, 30, 150, 75)),
])
def test_to_image_rect_scales(scale, expected):
    assert to_image_rect(Rect(10, 20, 100, 50), scale, (10_000, 10_000)) == expected


def test_to_image_rect_clamps():
    assert to_image_rect(Rect(-5, -5, 50, 50), 2.0, (60, 60)) == Rect(0, 0, 60, 60)
    assert to_image_rect(Rect(25, 25, 50, 50), 2.0, (60, 60)) == Rect(50, 50, 10, 10)


def test_measured_scale():
    assert measured_scale((2940, 1912), Rect(0, 0, 1470, 956)) == 2.0
    assert measured_scale((1920, 1080), Rect(0, 0, 1536, 864)) == 1.25


MAC_MONS = [{"left": 0, "top": 0, "width": 3390, "height": 1080},
            {"left": 0, "top": 0, "width": 1470, "height": 956},
            {"left": 1470, "top": 0, "width": 1920, "height": 1080}]


def test_match_monitor_macos_points():
    assert match_monitor(MAC_MONS, Rect(0, 0, 1470, 956), 2.0) is MAC_MONS[1]
    assert match_monitor(MAC_MONS, Rect(1470, 0, 1920, 1080), 1.0) is MAC_MONS[2]


WIN_MONS = [{"left": 0, "top": 0, "width": 3840, "height": 1080},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},   # 125% laptop
            {"left": 1920, "top": 0, "width": 1920, "height": 1080}]  # 100% external


def test_match_monitor_windows_physical_pixels():
    # Qt: native top-left, logical size.
    assert match_monitor(WIN_MONS, Rect(0, 0, 1536, 864), 1.25) is WIN_MONS[1]
    assert match_monitor(WIN_MONS, Rect(1920, 0, 1920, 1080), 1.0) is WIN_MONS[2]


def test_match_monitor_falls_back_to_position():
    assert match_monitor(WIN_MONS, Rect(1900, 5, 999, 999), 1.0) is WIN_MONS[2]


def _marked_capture(scale: float) -> Capture:
    """Logical 200x100 screen: white, with a solid blue logical box at (50,20)-(150,70)."""
    w, h = round(200 * scale), round(100 * scale)
    img = Image.new("RGB", (w, h), "white")
    img.paste((0, 0, 255), (round(50 * scale), round(20 * scale), round(150 * scale), round(70 * scale)))
    return Capture(img, Rect(0, 0, 200, 100), scale, datetime(2026, 1, 2, 3, 4, 5))


def _blue_count(img):
    return sum(n for n, c in img.getcolors(maxcolors=1_000_000) if c == (0, 0, 255))


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
def test_crop_matches_drawn_box(scale):
    c = _marked_capture(scale)
    out = crop(c, Rect(50, 20, 100, 50))
    exact_w, exact_h = 100 * scale, 50 * scale
    # Rounding outward: never smaller than the box, at most 1 px extra per side.
    assert exact_w <= out.width <= exact_w + 2 and exact_h <= out.height <= exact_h + 2
    assert _blue_count(out) == _blue_count(c.image)  # nothing of the box is lost
    if scale in (1.0, 2.0):  # integer pixel edges: exactly the box, nothing else
        assert {col for _, col in out.getcolors()} == {(0, 0, 255)}


def test_crop_none_is_full():
    c = _marked_capture(2.0)
    assert crop(c, None).size == c.image.size


def test_save_debug_writes_both(tmp_path):
    c = _marked_capture(2.0)
    full, part = save_debug(c, Rect(50, 20, 100, 50), tmp_path)
    assert full.exists() and part.exists()
    assert Image.open(part).size == (200, 100)
    assert Image.open(full).getpixel((100, 40)) == (255, 0, 0)  # red outline at box corner


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_native_resolution_flag_cleared():
    import mss.darwin as d

    cap.enable_native_resolution()
    assert not d.IMAGE_OPTIONS & d.kCGWindowImageNominalResolution
    assert cap.enable_native_resolution() is False  # idempotent
