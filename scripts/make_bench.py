"""Generate the benchmark set: ~100 screenshot-like images with known answers (deterministic).

    .venv/bin/python scripts/make_bench.py

Writes bench/images/*.png (2x "Retina" scale) and bench/cases.json. The PNGs are committed so
results are reproducible on machines without these fonts. Sentence translations were written by
hand as references for chrF.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "bench"
IMAGES = OUT / "images"
SCALE = 2
SEED = 7
FONT_DIRS = [Path("/System/Library/Fonts/Supplemental"), Path("/System/Library/Fonts"), Path("C:/Windows/Fonts")]
FONTS = ["Arial.ttf", "Georgia.ttf", "Verdana.ttf", "Times New Roman.ttf", "Trebuchet MS.ttf", "Tahoma.ttf"]
MONO = ["Menlo.ttc", "Courier New.ttf"]

SENTENCES: dict[str, list[tuple[str, str]]] = {
    "en": [(s, s) for s in [
        "The library opens at nine in the morning.", "Students can borrow up to five books at once.",
        "Please return all books within two weeks.", "The meeting room is on the third floor.",
        "Lunch will be served at half past twelve.", "Parking is free for visitors after six.",
        "The new software update fixes several bugs.", "Remember to save your work every hour.",
        "Our office will be closed on public holidays.", "Tickets can be booked online or by phone.",
        "The battery lasts about ten hours.", "Contact support if the problem continues.",
    ]],
    "es": [
        ("El tren sale a las ocho de la mañana.", "The train leaves at eight in the morning."),
        ("La biblioteca cierra los domingos.", "The library is closed on Sundays."),
        ("Por favor, apague su teléfono durante la reunión.", "Please turn off your phone during the meeting."),
        ("El museo abre a las diez y cierra a las seis.", "The museum opens at ten and closes at six."),
        ("Necesitamos comprar pan, leche y huevos.", "We need to buy bread, milk and eggs."),
        ("La reunión se ha cambiado al jueves por la tarde.", "The meeting has been moved to Thursday afternoon."),
        ("El precio incluye el desayuno y el aparcamiento.", "The price includes breakfast and parking."),
        ("No se permite fumar en el edificio.", "Smoking is not allowed in the building."),
        ("Mi hermana vive en una ciudad cerca del mar.", "My sister lives in a city near the sea."),
        ("El vuelo llega con veinte minutos de retraso.", "The flight is arriving twenty minutes late."),
        ("Gracias por su compra, vuelva pronto.", "Thank you for your purchase, come back soon."),
        ("La farmacia está a la derecha del banco.", "The pharmacy is to the right of the bank."),
    ],
    "fr": [
        ("Le magasin ouvre à neuf heures.", "The shop opens at nine o'clock."),
        ("Il pleut beaucoup en automne dans cette région.", "It rains a lot in autumn in this region."),
        ("Veuillez fermer la porte en sortant.", "Please close the door when leaving."),
        ("Le train pour Paris part du quai numéro trois.", "The train to Paris leaves from platform three."),
        ("Nous avons réservé une table pour quatre personnes.", "We have booked a table for four people."),
        ("Le cours de français commence lundi prochain.", "The French course starts next Monday."),
        ("Les enfants jouent dans le jardin après l'école.", "The children play in the garden after school."),
        ("Le musée est gratuit le premier dimanche du mois.", "The museum is free on the first Sunday of the month."),
        ("Il faut présenter une pièce d'identité à l'entrée.", "You must show an identity document at the entrance."),
        ("La boulangerie vend du pain frais tous les matins.", "The bakery sells fresh bread every morning."),
        ("Mon frère travaille dans un hôpital.", "My brother works in a hospital."),
        ("Le concert a été annulé à cause de la pluie.", "The concert was cancelled because of the rain."),
    ],
    "de": [
        ("Der Zug fährt um acht Uhr ab.", "The train leaves at eight o'clock."),
        ("Bitte schließen Sie das Fenster.", "Please close the window."),
        ("Das Geschäft ist am Sonntag geschlossen.", "The shop is closed on Sunday."),
        ("Wir treffen uns morgen vor dem Bahnhof.", "We are meeting tomorrow in front of the station."),
        ("Das Essen in diesem Restaurant ist sehr gut.", "The food in this restaurant is very good."),
        ("Meine Schwester lernt seit zwei Jahren Spanisch.", "My sister has been learning Spanish for two years."),
        ("Der Arzt hat heute keine Sprechstunde.", "The doctor has no office hours today."),
        ("Im Winter fahren wir oft in die Berge.", "In winter we often go to the mountains."),
        ("Die Bibliothek öffnet um neun Uhr.", "The library opens at nine o'clock."),
        ("Bitte warten Sie hier, bis Ihr Name aufgerufen wird.", "Please wait here until your name is called."),
        ("Das Konzert beginnt um zwanzig Uhr.", "The concert starts at eight p.m."),
        ("Vielen Dank für Ihre Hilfe.", "Thank you very much for your help."),
    ],
}
COLORS = {"red": (220, 40, 40), "blue": (40, 90, 220), "green": (40, 160, 70), "yellow": (240, 200, 30)}
SHAPES = ["circle", "square", "triangle"]


def font(names: list[str], size: int) -> ImageFont.FreeTypeFont:
    for name in names:
        for d in FONT_DIRS:
            if (d / name).exists():
                return ImageFont.truetype(str(d / name), size * SCALE)
    return ImageFont.load_default(size * SCALE)


class Canvas:
    """Logical-size drawing helper; pixels are SCALE x logical."""

    def __init__(self, w: int, h: int, bg: tuple[int, int, int]) -> None:
        self.w, self.h = w, h
        self.img = Image.new("RGB", (w * SCALE, h * SCALE), bg)
        self.d = ImageDraw.Draw(self.img)

    def text(self, x: int, y: int, s: str, f: ImageFont.FreeTypeFont, fill: Any) -> None:
        self.d.text((x * SCALE, y * SCALE), s, fill=fill, font=f)

    def rect(self, x0: int, y0: int, x1: int, y1: int, fill: Any = None, outline: Any = None) -> None:
        self.d.rectangle((x0 * SCALE, y0 * SCALE, x1 * SCALE, y1 * SCALE), fill=fill, outline=outline,
                         width=SCALE)

    def save(self, name: str) -> str:
        path = IMAGES / f"{name}.png"
        self.img.save(path, optimize=True)
        return f"bench/images/{name}.png"


def wrap(sentences: list[str], f: ImageFont.FreeTypeFont, max_px: int) -> list[str]:
    """Greedy word wrap to max_px (pixel width)."""
    lines, line = [], ""
    for word in " ".join(sentences).split():
        trial = f"{line} {word}".strip()
        if f.getlength(trial) <= max_px or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + ([line] if line else [])


STYLES = [  # (name, bg, fg, size)
    ("light", (255, 255, 255), (20, 20, 20), 18), ("dark", (30, 32, 36), (235, 235, 235), 18),
    ("small", (250, 250, 248), (30, 30, 30), 12), ("lowcontrast", (235, 235, 235), (140, 140, 140), 18),
    ("large", (255, 252, 240), (10, 10, 10), 24),
]


def paragraph_case(rng: random.Random, i: int, lang: str, style: tuple[Any, ...], n_sent: int,
                   distractor: bool) -> dict[str, Any]:
    name, bg, fg, size = style
    pairs = rng.sample(SENTENCES[lang], n_sent)
    f = font([rng.choice(FONTS)], size)
    c = Canvas(800, 500, bg)
    top = 70 if distractor else 30
    lines = wrap([p[0] for p in pairs], f, 700 * SCALE)
    step = int(size * 1.6)
    for k, line in enumerate(lines):
        c.text(40, top + k * step, line, f, fg)
    height = len(lines) * step + 10
    if distractor:  # text outside the box that must NOT be read
        c.text(40, 20, "Navigation  Home  Help", font(["Arial.ttf"], 14), (120, 120, 120))
        c.text(40, top + height + 30, "Footer text outside the selection", font(["Arial.ttf"], 13), (120, 120, 120))
    rect = [30, top - 8, 740, height + 6]
    case_id = f"p{i:02d}_{lang}_{name}"
    return {"id": case_id, "kind": "paragraph", "image": c.save(case_id), "rect": rect, "lang": lang,
            "style": name, "text": "\n".join(lines), "en_ref": " ".join(p[1] for p in pairs)}


def receipt_case(rng: random.Random, i: int) -> dict[str, Any]:
    items = rng.sample([("Coffee", 3.5), ("Bagel", 2.75), ("Orange juice", 4.2), ("Muffin", 3.1),
                        ("Sandwich", 7.9), ("Salad", 8.4), ("Tea", 2.6), ("Cookie", 1.95)], 4)
    total = round(sum(p for _, p in items), 2)
    f, fb = font(MONO, 15), font(MONO, 17)
    c = Canvas(420, 360, (252, 252, 250))
    c.text(40, 25, "CORNER CAFE", fb, (10, 10, 10))
    lines = ["CORNER CAFE"]
    for k, (item, price) in enumerate(items):
        row = f"{item:<16}{price:>6.2f}"
        c.text(40, 70 + k * 30, row, f, (20, 20, 20))
        lines.append(row)
    trow = f"{'TOTAL':<16}{total:>6.2f}"
    c.text(40, 70 + 4 * 30 + 20, trow, fb, (0, 0, 0))
    lines.append(trow)
    case_id = f"r{i:02d}_receipt"
    return {"id": case_id, "kind": "receipt", "image": c.save(case_id), "rect": [30, 15, 380, 260], "lang": "en",
            "style": "mono", "text": "\n".join(lines), "total": f"{total:.2f}",
            "cheapest": min(items, key=lambda t: t[1])[0]}


def ui_case(rng: random.Random, i: int) -> dict[str, Any]:
    title = rng.choice(["Sign in to continue", "Update available", "Delete this file?", "Save changes?"])
    body = rng.choice(["Your session expired after 30 minutes.", "Version 4.2 includes security fixes.",
                       "This action cannot be undone.", "You have 3 unsaved documents."])
    buttons = rng.choice([("Cancel", "OK"), ("Later", "Install"), ("Keep", "Delete"), ("Discard", "Save")])
    c = Canvas(520, 260, (236, 238, 242))
    c.rect(20, 20, 500, 240, fill=(255, 255, 255), outline=(200, 200, 205))
    c.text(45, 45, title, font(["Arial.ttf"], 20), (15, 15, 15))
    c.text(45, 90, body, font(["Arial.ttf"], 15), (70, 70, 70))
    for k, label in enumerate(buttons):
        x = 280 + k * 110
        c.rect(x, 175, x + 95, 210, fill=(40, 110, 230) if k else (230, 230, 235))
        c.text(x + 14, 183, label, font(["Arial.ttf"], 15), (255, 255, 255) if k else (20, 20, 20))
    case_id = f"u{i:02d}_dialog"
    return {"id": case_id, "kind": "ui", "image": c.save(case_id), "rect": [20, 20, 480, 220], "lang": "en",
            "style": "ui", "text": "\n".join([title, body, " ".join(buttons)])}


def code_case(rng: random.Random, i: int) -> dict[str, Any]:
    fn = rng.choice(["total_price", "load_config", "send_email", "parse_date"])
    lines = [f"def {fn}(items):", "    result = 0", "    for item in items:",
             "        result += item.value", "    return result"]
    c = Canvas(560, 240, (40, 42, 54))
    f = font(MONO, 16)
    for k, line in enumerate(lines):
        c.text(30, 30 + k * 30, line, f, (230, 230, 230))
    case_id = f"c{i:02d}_code"
    return {"id": case_id, "kind": "code", "image": c.save(case_id), "rect": [20, 20, 540, 200], "lang": "en",
            "style": "code", "text": "\n".join(lines)}


def scene_case(rng: random.Random, i: int) -> dict[str, Any]:
    """Simple drawn scene with known shapes, colours and counts."""
    shape = rng.choice(SHAPES)
    color = rng.choice(list(COLORS))
    count = rng.randint(1, 4)
    c = Canvas(640, 400, (250, 250, 250))
    xs = rng.sample(range(60, 520, 120), count)
    for x in xs:
        y = rng.randint(80, 260)
        box = (x * SCALE, y * SCALE, (x + 80) * SCALE, (y + 80) * SCALE)
        if shape == "circle":
            c.d.ellipse(box, fill=COLORS[color])
        elif shape == "square":
            c.d.rectangle(box, fill=COLORS[color])
        else:
            c.d.polygon([((x + 40) * SCALE, y * SCALE), (x * SCALE, (y + 80) * SCALE),
                         ((x + 80) * SCALE, (y + 80) * SCALE)], fill=COLORS[color])
    case_id = f"s{i:02d}_{count}{color}{shape}"
    numbers = {1: ["one", "1"], 2: ["two", "2"], 3: ["three", "3"], 4: ["four", "4"]}
    return {"id": case_id, "kind": "scene", "image": c.save(case_id), "rect": None, "lang": None,
            "style": "scene", "text": "", "shape": shape, "color": color, "count": count,
            "vision": [
                {"q": f"What color is the {shape}?" if count == 1 else f"What color are the {shape}s?",
                 "any": [color]},
                {"q": f"How many {shape}s are in the picture?", "any": numbers[count]},
                {"q": "Describe this image.", "any": [shape, color]},
            ]}


def agent_cases(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Questions for the agent suite (expected tools + answer checks)."""
    out: list[dict[str, Any]] = []
    para = [c for c in cases if c["kind"] == "paragraph"]
    en = [c for c in para if c["lang"] == "en"][:6]
    foreign = [c for c in para if c["lang"] != "en"]
    for c in en[:4]:
        out.append({"case": c["id"], "q": "what does this say?", "tools": [], "check": {"chrf_ref": c["text"]}})
    for c in en[4:6]:
        out.append({"case": c["id"], "q": "summarize this", "tools": [], "check": {}})
    for c in en[:3]:
        out.append({"case": c["id"], "q": "copy the text", "tools": ["copy_to_clipboard"],
                    "check": {"clipboard_ref": c["text"]}})
    for c in foreign[:5]:
        out.append({"case": c["id"], "q": "translate this", "tools": ["translate"], "check": {"chrf_ref": c["en_ref"]}})
    for c in foreign[5:10]:
        out.append({"case": c["id"], "q": "translate this and copy it", "tools": ["translate", "copy_to_clipboard"],
                    "check": {"clipboard_ref": c["en_ref"]}})
    for c in foreign[10:13]:
        out.append({"case": c["id"], "q": "what does this say?", "tools": [], "check": {}})
    for c in [c for c in cases if c["kind"] == "receipt"][:4]:
        out.append({"case": c["id"], "q": "what is the total?", "tools": [], "check": {"any": [c["total"]]}})
    for c in [c for c in cases if c["kind"] == "receipt"][:3]:
        out.append({"case": c["id"], "q": "which item is the cheapest?", "tools": [],
                    "check": {"any": [c["cheapest"].lower()]}, "quality_only": True})
    for c in [c for c in cases if c["kind"] == "scene"][:4]:
        out.append({"case": c["id"], "q": "what is in this picture?", "tools": ["describe_image"],
                    "check": {"any": [c["shape"], c["color"]]}})
    return out


def main() -> int:
    IMAGES.mkdir(parents=True, exist_ok=True)
    for old in IMAGES.glob("*.png"):
        old.unlink()
    rng = random.Random(SEED)
    cases: list[dict[str, Any]] = []
    i = 0
    for lang in ("en", "es", "fr", "de"):
        for style in STYLES:
            for n_sent, distractor in ((2, False), (4, True)):
                cases.append(paragraph_case(rng, i, lang, style, n_sent, distractor))
                i += 1
    long_ids = []
    for lang in ("es", "fr", "de"):  # long paragraphs (ablation: long tool arguments)
        for _ in range(2):
            cases.append(paragraph_case(rng, i, lang, STYLES[0], 8, False))
            long_ids.append(cases[-1]["id"])
            i += 1
    cases += [receipt_case(rng, k) for k in range(6)]
    cases += [ui_case(rng, k) for k in range(5)]
    cases += [code_case(rng, k) for k in range(3)]
    cases += [scene_case(rng, k) for k in range(12)]
    doc = {
        "_about": "Generated by scripts/make_bench.py (seed 7). Logical canvas sizes at scale 2; rect in logical px "
                  "(null = full image). en_ref = hand-written English reference translation.",
        "scale": SCALE, "cases": cases, "agent": agent_cases(cases), "long_paragraphs": long_ids,
    }
    (OUT / "cases.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    kinds: dict[str, int] = {}
    for c in cases:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    vision_q = sum(len(c.get("vision", [])) for c in cases)
    print(f"{len(cases)} images {kinds}; {len(doc['agent'])} agent questions; {vision_q} vision questions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
