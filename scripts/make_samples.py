"""Generate the 5 sample screenshots in samples/ (Retina-style, scale 2) + samples.json.

Run once: .venv/bin/python scripts/make_samples.py   (the PNGs are committed)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "samples"
SCALE = 2
LOGICAL = (800, 500)
FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def font(size: int) -> ImageFont.FreeTypeFont:
    """A real TrueType font at `size` logical px (scaled for Retina)."""
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size * SCALE)
    return ImageFont.load_default(size * SCALE)


def canvas(color: str = "white") -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (LOGICAL[0] * SCALE, LOGICAL[1] * SCALE), color)
    return img, ImageDraw.Draw(img)


def text(d: ImageDraw.ImageDraw, xy: tuple[int, int], s: str, size: int = 18, fill: str = "black") -> None:
    d.text((xy[0] * SCALE, xy[1] * SCALE), s, fill=fill, font=font(size))


def lines(d: ImageDraw.ImageDraw, x: int, y: int, rows: list[str], size: int = 18, gap: int = 30) -> None:
    for i, row in enumerate(rows):
        text(d, (x, y + i * gap), row, size)


def english_paragraph() -> dict:
    img, d = canvas()
    text(d, (40, 30), "Outside heading that is not boxed", 22, "gray")
    rows = ["The library opens at nine in the morning.",
            "Students can borrow up to five books at once.",
            "Please return them within two weeks."]
    lines(d, 40, 120, rows)
    text(d, (40, 300), "Footer text also outside the box", 16, "gray")
    img.save(OUT / "1_english_paragraph.png")
    return {"file": "1_english_paragraph.png", "rect": [30, 110, 520, 100],
            "text": "\n".join(rows), "language": "en"}


def spanish_text() -> dict:
    img, d = canvas("#f4f1ea")
    rows = ["El tren sale a las ocho de la mañana.",
            "Por favor, compre su billete en la estación.",
            "Gracias por viajar con nosotros."]
    lines(d, 60, 160, rows, 20, 34)
    img.save(OUT / "2_spanish_text.png")
    return {"file": "2_spanish_text.png", "rect": [50, 150, 560, 110],
            "text": "\n".join(rows), "language": "es"}


def french_menu() -> dict:
    img, d = canvas("#fffaf0")
    text(d, (300, 30), "Menu du jour", 28)
    items = [("Soupe à l'oignon", "7 €"), ("Salade niçoise", "12 €"),
             ("Poulet rôti aux herbes", "18 €"), ("Tarte aux pommes", "6 €")]
    for i, (dish, price) in enumerate(items):
        text(d, (120, 110 + i * 50), dish, 20)
        text(d, (600, 110 + i * 50), price, 20)
    img.save(OUT / "3_french_menu.png")
    expected = ["Menu du jour"] + [f"{a} {b}" for a, b in items]
    return {"file": "3_french_menu.png", "rect": [100, 20, 600, 320],
            "text": "\n".join(expected), "language": "fr"}


def two_columns() -> dict:
    img, d = canvas()
    left = ["Solar panels turn sunlight", "into electricity for homes", "and small businesses."]
    right = ["Wind turbines work best", "on open hills and coasts", "where the air moves fast."]
    lines(d, 40, 80, left, 18, 32)
    lines(d, 430, 80, right, 18, 32)
    img.save(OUT / "4_two_columns.png")
    return {"file": "4_two_columns.png", "rect": None,
            "text": "\n".join(left + right), "language": "en"}


def picture_no_text() -> dict:
    img, d = canvas("#87ceeb")
    s = SCALE
    d.rectangle((0, 380 * s, 800 * s, 500 * s), fill="#3c9a3c")  # grass
    d.ellipse((620 * s, 40 * s, 720 * s, 140 * s), fill="#ffd700")  # sun
    d.rectangle((200 * s, 250 * s, 400 * s, 400 * s), fill="#b22222")  # house
    d.polygon([(180 * s, 250 * s), (300 * s, 160 * s), (420 * s, 250 * s)], fill="#5a3a1a")  # roof
    d.rectangle((280 * s, 320 * s, 320 * s, 400 * s), fill="#5a3a1a")  # door
    img.save(OUT / "5_picture_no_text.png")
    return {"file": "5_picture_no_text.png", "rect": [150, 130, 600, 300], "text": "",
            "language": None, "describe_keywords": ["house", "home", "building", "sun", "roof", "sky"]}


def french_long_paragraph() -> dict:
    """A long paragraph (15 lines): catches slow agent tool calls on real-length text."""
    img, d = canvas("#ffffff")
    rows = [
        "Autrefois quand j'entendais parler des joies naïves de l'enfance,",
        "des étourderies de cet âge, du bonheur de la première jeunesse,",
        "le seul véritable de la vie, mon coeur se serrait. Je n'ai rien",
        "connu de tout cela; et bien plus cet âge a été pour moi une époque",
        "continue de malheur, et de haine, et de désirs de vengeance",
        "toujours impuissants. Tout mon malheur peut se résumer en deux",
        "mots: jamais on ne m'a permis de parler à un enfant de mon âge.",
        "Et mes parents, s'ennuyant beaucoup par suite de leur séparation",
        "de toute société, m'honoraient d'une attention continue. Pour ces",
        "deux causes, à cette époque de la vie si gaie pour les autres",
        "enfants, j'étais méchant, sombre, déraisonnable, esclave en un mot,",
        "dans le pire sens du mot, et peu à peu je pris les sentiments de",
        "cet état. Le peu de bonheur que je pouvais accrocher était",
        "préservé par le mensonge.",
    ]
    lines(d, 30, 20, rows, 15, 30)
    img.save(OUT / "6_french_long_paragraph.png")
    return {"file": "6_french_long_paragraph.png", "rect": [20, 10, 760, 440],
            "text": "\n".join(rows), "language": "fr"}


def main() -> int:
    OUT.mkdir(exist_ok=True)
    samples = [english_paragraph(), spanish_text(), french_menu(), two_columns(), picture_no_text(),
               french_long_paragraph()]
    meta = {"scale": SCALE, "logical_size": list(LOGICAL), "samples": samples}
    (OUT / "samples.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(samples)} samples to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
