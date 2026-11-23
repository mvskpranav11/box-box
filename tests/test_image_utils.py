from datetime import datetime

from PIL import Image

from capture import Capture, Rect
from utils.image import downscale_max, pad_rect, to_png_bytes, vision_image


def test_pad_rect_grows_15_percent():
    assert pad_rect(Rect(100, 100, 200, 100), (1000, 1000)) == Rect(70, 85, 260, 130)


def test_pad_rect_clamps_to_screen():
    assert pad_rect(Rect(0, 0, 100, 100), (110, 110)) == Rect(0, 0, 110, 110)


def test_downscale_max():
    assert downscale_max(Image.new("RGB", (2940, 1912))).size == (1280, 832)
    assert downscale_max(Image.new("RGB", (1000, 3000))).size == (427, 1280)
    small = Image.new("RGB", (400, 300))
    assert downscale_max(small) is small


def test_png_bytes():
    assert to_png_bytes(Image.new("RGB", (4, 4))).startswith(b"\x89PNG")


def test_vision_image_box_and_full():
    cap = Capture(Image.new("RGB", (2000, 1000)), Rect(0, 0, 1000, 500), 2.0, datetime.now())
    assert vision_image(cap, Rect(100, 100, 200, 100)).size == (520, 260)  # padded, 2x
    assert vision_image(cap, None).size == (1280, 640)
