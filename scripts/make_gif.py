"""Turn a screen recording (.mov/.mp4) into a README-ready GIF. No ffmpeg install needed:
PyAV (already installed with faster-whisper) decodes, Pillow writes the GIF.

    .venv/bin/python scripts/make_gif.py ~/Desktop/demo.mov docs/demo.gif
    .venv/bin/python scripts/make_gif.py demo.mov docs/demo.gif --width 800 --fps 8 --start 2 --end 40
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image


def frame_times(duration: float, fps: float, start: float = 0.0, end: float | None = None) -> list[float]:
    """Timestamps (seconds) to keep: every 1/fps between start and end (clamped to the video)."""
    end = duration if end is None else min(end, duration)
    start = max(0.0, start)
    if fps <= 0 or end <= start:
        return []
    step, times, t = 1.0 / fps, [], start
    while t < end - 1e-9:
        times.append(round(t, 6))
        t += step
    return times


def resize_to_width(image: Image.Image, width: int) -> Image.Image:
    """Keep aspect ratio; never upscale."""
    if image.width <= width:
        return image
    height = max(1, round(image.height * width / image.width))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def make_gif(src: Path, dest: Path, width: int = 960, fps: float = 10, start: float = 0.0,
             end: float | None = None, colors: int = 128) -> int:
    """Write the GIF; returns the number of frames."""
    import av

    with av.open(str(src)) as container:
        stream = container.streams.video[0]
        duration = float(stream.duration * stream.time_base) if stream.duration else float(container.duration or 0) / 1e6
        wanted = frame_times(duration, fps, start, end)
        frames: list[Image.Image] = []
        i = 0
        for frame in container.decode(stream):
            if i >= len(wanted):
                break
            t = float(frame.pts * stream.time_base) if frame.pts is not None else 0.0
            if t + 1e-6 >= wanted[i]:
                image = resize_to_width(frame.to_image().convert("RGB"), width)
                frames.append(image.quantize(colors=colors, method=Image.Quantize.MEDIANCUT))
                while i < len(wanted) and wanted[i] <= t + 1e-6:
                    i += 1
    if not frames:
        raise ValueError("No frames in that time range")
    dest.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(dest, save_all=True, append_images=frames[1:], duration=round(1000 / fps), loop=0,
                   optimize=True, disposal=1)
    return len(frames)


def main() -> int:
    parser = argparse.ArgumentParser(description="Screen recording -> GIF")
    parser.add_argument("src", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--fps", type=float, default=10)
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--end", type=float, default=None)
    parser.add_argument("--colors", type=int, default=128)
    a = parser.parse_args()
    n = make_gif(a.src, a.dest, a.width, a.fps, a.start, a.end, a.colors)
    size = a.dest.stat().st_size / 2**20
    print(f"Wrote {a.dest} ({n} frames, {size:.1f} MB)")
    if size > 10:
        print("Tip: GitHub READMEs load best under ~10 MB: try --width 800 --fps 8, or trim with --start/--end.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
