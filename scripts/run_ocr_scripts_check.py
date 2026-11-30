"""Check OCR on non-Latin scripts: built-in model vs the per-script model (real models).

    .venv/bin/python scripts/run_ocr_scripts_check.py

Renders a sentence per script with Qt (proper shaping for Arabic/Devanagari, unlike plain
Pillow), OCRs it with the built-in model, downloads that script's model (about 8 MB each,
checksum-verified, into ~/.box_box/models/ocr) and OCRs again. Prints character error rates.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter  # noqa: E402

from scripts.bench_metrics import cer  # noqa: E402
from setup_check import download_ocr_script  # noqa: E402
from tools.read_text import SCRIPT_LABELS, OcrEngine, script_model_present  # noqa: E402

SENTENCES = {
    "cyrillic": "Поезд отправляется в восемь часов утра.",
    "korean": "기차는 아침 여덟 시에 출발합니다.",
    "arabic": "يغادر القطار في الساعة الثامنة صباحا.",
    "devanagari": "ट्रेन सुबह आठ बजे निकलती है।",
    "el": "Το τρένο φεύγει στις οκτώ το πρωί.",
    "th": "รถไฟออกเวลาแปดโมงเช้า",
}


def render(text: str) -> Image.Image:
    """Draw text like a 2x Retina screen line, with OS text shaping."""
    img = QImage(1800, 200, QImage.Format.Format_RGB888)
    img.fill(QColor("white"))
    painter = QPainter(img)
    font = QFont()
    font.setPixelSize(52)
    painter.setFont(font)
    painter.setPen(QColor("black"))
    painter.drawText(img.rect().adjusted(40, 0, -40, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
    painter.end()
    ptr = img.constBits()
    return Image.frombuffer("RGB", (img.width(), img.height()), bytes(ptr), "raw", "RGB", img.bytesPerLine(), 1)


def read(engine: OcrEngine, image: Image.Image) -> str:
    return " ".join(b.text for b in engine.recognize(image))


def main() -> int:
    QGuiApplication(sys.argv)
    builtin = OcrEngine("default")
    rows = []
    for script, text in SENTENCES.items():
        image = render(text)
        before = cer(read(builtin, image), text)
        if not script_model_present(script):
            t = time.perf_counter()
            print(download_ocr_script(script, lambda _p: None, lambda: False), f"({time.perf_counter() - t:.1f} s)")
        engine = OcrEngine(script)
        out = read(engine, image)
        after = cer(out, text)
        rows.append((SCRIPT_LABELS[script], before, after, out))
        print(f"{script:10s} built-in CER {before:.2f} -> script model CER {after:.2f}   {out!r}")
    print("\n| Script | Built-in model | Script model |\n|---|---|---|")
    for label, before, after, _ in rows:
        print(f"| {label} | {100 * before:.0f}% | **{100 * after:.0f}%** |")
    return 0 if all(after < 0.15 for _, _, after, _ in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
