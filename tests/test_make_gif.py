from fractions import Fraction

import pytest
from PIL import Image

from scripts.make_gif import frame_times, make_gif, resize_to_width


def test_frame_times():
    assert frame_times(1.0, 4) == [0.0, 0.25, 0.5, 0.75]
    assert frame_times(10.0, 2, start=3, end=5) == [3.0, 3.5, 4.0, 4.5]
    assert frame_times(2.0, 1, end=99) == [0.0, 1.0]
    assert frame_times(1.0, 0) == [] and frame_times(1.0, 5, start=2) == []


def test_resize_to_width_never_upscales():
    big, small = Image.new("RGB", (2000, 1000)), Image.new("RGB", (400, 300))
    assert resize_to_width(big, 800).size == (800, 400)
    assert resize_to_width(small, 800) is small


def test_make_gif_from_tiny_video(tmp_path):
    av = pytest.importorskip("av")
    src = tmp_path / "clip.mp4"
    with av.open(str(src), "w") as out:
        stream = out.add_stream("mpeg4", rate=20)
        stream.width, stream.height, stream.pix_fmt = 320, 240, "yuv420p"
        stream.time_base = Fraction(1, 20)
        for k in range(40):  # 2 s; a moving square so every frame differs (Pillow merges identical frames)
            img = Image.new("RGB", (320, 240), "white")
            img.paste((40, 90, 220), (k * 7, 100, k * 7 + 40, 140))
            frame = av.VideoFrame.from_image(img)
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    dest = tmp_path / "out.gif"
    n = make_gif(src, dest, width=160, fps=5)
    gif = Image.open(dest)
    assert 8 <= n <= 10 and gif.size == (160, 120) and gif.n_frames == n
