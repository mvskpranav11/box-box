from capture import Rect
from tools.base import OcrBox
from tools.read_text import NO_TEXT, ReadTextTool, group_into_lines, is_noise, keep_inside, order_lines
from tools.base import run_tool

from tests.fakes import FakeOcr


def B(text, x0, y0, x1, y1):
    return OcrBox(text, x0, y0, x1, y1)


def test_lines_top_to_bottom_left_to_right():
    boxes = [B("world", 120, 10, 200, 30), B("Second", 10, 50, 100, 70), B("Hello", 10, 12, 100, 32)]
    assert order_lines(boxes) == ["Hello world", "Second"]


def test_slanted_line_stays_one_line():
    boxes = [B("a", 0, 0, 40, 20), B("b", 50, 4, 90, 24), B("c", 100, 8, 140, 28)]
    assert group_into_lines(boxes) == ["a b c"]


def _column(x, words, top=100):
    return [B(f"{words} line {i} with plenty of prose words", x, top + i * 30, x + 300, top + i * 30 + 20)
            for i in range(3)]


def test_two_prose_columns_read_column_by_column():
    boxes = _column(0, "left") + _column(400, "right")
    lines = order_lines(boxes)
    assert lines[:3] == [f"left line {i} with plenty of prose words" for i in range(3)]
    assert lines[3:] == [f"right line {i} with plenty of prose words" for i in range(3)]


def test_heading_above_columns():
    boxes = [B("Big heading across the page", 0, 0, 700, 40)] + _column(0, "left") + _column(400, "right")
    lines = order_lines(boxes)
    assert lines[0] == "Big heading across the page"
    assert lines[1].startswith("left line 0") and lines[4].startswith("right line 0")


def test_menu_rows_stay_rows():
    boxes = [B("Soup", 0, 0, 60, 20), B("$5", 400, 0, 430, 20),
             B("Salad", 0, 30, 70, 50), B("$7", 400, 30, 430, 50)]
    assert order_lines(boxes) == ["Soup $5", "Salad $7"]


def test_keep_inside_uses_centre():
    inside, edge = B("in", 10, 10, 50, 30), B("out", 90, 10, 150, 30)
    assert keep_inside([inside, edge], Rect(0, 0, 100, 100)) == [inside]


def test_box_mode_ocr_filters_padding_text(make_session):
    # Box (50,50,200,100) logical -> padded (20,35)-(280,165) -> image px offset (40,70).
    # In the padded crop: one line inside the box, one in the padding above it.
    ocr = FakeOcr([B("Inside text", 100, 60, 300, 90), B("Neighbour above", 100, 0, 300, 20)])
    session = make_session(ocr=ocr)
    result = run_tool(ReadTextTool(), {}, session)
    assert result.ok and result.text == "Inside text"


def test_full_screen_no_filter(make_session):
    ocr = FakeOcr([B("Top", 0, 0, 50, 20), B("Bottom", 0, 500, 80, 520)])
    result = run_tool(ReadTextTool(), {}, make_session(rect=None, ocr=ocr))
    assert result.text == "Top\nBottom"


def test_no_text(make_session):
    result = run_tool(ReadTextTool(), {}, make_session())
    assert result.ok and result.text == NO_TEXT and result.data["empty"]


def test_ocr_cached_per_capture(make_session):
    ocr = FakeOcr([B("Hi", 100, 60, 300, 90)])
    session = make_session(ocr=ocr)
    run_tool(ReadTextTool(), {}, session)
    run_tool(ReadTextTool(), {}, session)
    assert ocr.calls == 1


def test_noise_filter():
    assert is_noise(OcrBox("1", 0, 0, 500, 400, 0.82))  # a door read as "1"
    assert is_noise(OcrBox("_", 0, 0, 50, 50, 0.99))
    assert not is_noise(OcrBox("3", 0, 0, 20, 30, 0.97))  # a confident page number
    assert not is_noise(OcrBox("7 €", 0, 0, 60, 30, 0.6))
    assert order_lines([OcrBox("O", 0, 0, 200, 200, 0.73)]) == []


def test_script_registry_and_params():
    from config import OCR_SCRIPTS
    from tools.read_text import SCRIPT_LABELS, ocr_params, script_model_key, script_model_source

    assert set(SCRIPT_LABELS) == set(OCR_SCRIPTS)
    url, sha = script_model_source("cyrillic")  # read from the installed RapidOCR registry
    assert url.endswith(script_model_key("cyrillic") + ".onnx") and len(sha) == 64
    base = ocr_params("default", None)
    assert "Rec.model_path" not in base and base["Global.use_cls"] is False
    from pathlib import Path

    model = Path("/m/k.onnx")
    p = ocr_params("korean", model)
    assert p["Rec.model_path"] == str(model) and p["Rec.lang_type"].value == "korean"  # OS-native separators


def test_engine_falls_back_when_script_model_missing(tmp_path, monkeypatch):
    from tools import read_text

    monkeypatch.setattr(read_text, "script_model_path", lambda s: tmp_path / "missing.onnx")
    seen = {}

    class FakeRapid:
        def __init__(self, params):
            seen.update(params)

    import rapidocr
    monkeypatch.setattr(rapidocr, "RapidOCR", FakeRapid)
    engine = read_text.OcrEngine("cyrillic")
    engine.load()
    assert "Rec.model_path" not in seen  # built-in model used until the download happens
