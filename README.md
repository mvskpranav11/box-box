# BOX BOX

[![tests](https://github.com/mvskpranav11/box-box/actions/workflows/tests.yml/badge.svg)](https://github.com/mvskpranav11/box-box/actions/workflows/tests.yml)

A free, fully offline desktop AI helper. Press a hotkey, the screen freezes, draw a box (or take
the full screen), then **copy the text**, **translate** it, **describe** the picture, or **ask**
anything about it, by typing or by voice. Answers appear in a small bubble and can be read aloud.

Everything runs on your computer: OCR (RapidOCR), translation (Argos), speech-to-text
(faster-whisper), speech (system voice) and two local models through **Ollama**
(`qwen2.5:3b` for answers and tool use, `qwen2.5vl:3b` for images). The internet is only needed
once, to download the models.

> Used daily on macOS (Apple Silicon, 8 GB RAM). The automated tests run on **macOS and Windows**
> (Python 3.13) on every push; the live app (hotkey, capture, voice) is hand-tested on macOS only.

---

**Benchmark:** on an 8 GB laptop, short-choice tool schemas made "translate and copy" 2.8× faster
with 100% correct copies (vs 17%), OCR tuning cut character errors from 3.0% to 0.04%, and the 3B
agent beat the 7B. See [docs/BENCHMARK.md](docs/BENCHMARK.md).

## 1. Requirements

- macOS 13+ or Windows 10/11
- **Python 3.13** recommended (that's what CI tests; 3.11+ should work): <https://www.python.org/downloads/>
- About **10 GB free disk** (Python packages ~2.5 GB, models ~7 GB)
- 8 GB RAM works; close heavy apps (browsers) for the smoothest experience

## 2. Install Ollama and pull the models

1. Download and install Ollama: <https://ollama.com/download>. Open it once; it runs in the menu bar / tray.
2. Pull the models (one time):

```bash
ollama pull qwen2.5:3b
```
```bash
ollama pull qwen2.5vl:3b
```

Optional, a faster but weaker image model (see [Image model choice](#image-model-choice)):

```bash
ollama pull moondream
```

## 3. Get BOX BOX and install it

Clone the repository, then, in a terminal inside it:

```bash
git clone https://github.com/mvskpranav11/box-box.git && cd box-box
```


**macOS**

```bash
python3 -m venv .venv
```
```bash
.venv/bin/pip install -r requirements.txt
```

**Windows (PowerShell)**

```bash
py -3 -m venv .venv
```
```bash
.venv\Scripts\pip install -r requirements.txt
```

## 4. Start it

**macOS:** `.venv/bin/python main.py`  **Windows:** `.venv\Scripts\python main.py`

```bash
.venv/bin/python main.py
```

A **B** icon appears in the menu bar (macOS) or the system tray (Windows). The very first start
can take ~20 s (Python prepares its files once); later starts take a few seconds. On the first start the
**Setup** window opens and checks everything. Each ❌ row has a button that fixes it. Nothing
downloads until you press a button, and each one says how big it is:

| Row | What the button does |
|---|---|
| Ollama | opens the Ollama download page |
| Agent model / Image model | downloads the model through Ollama, with progress |
| Translation | asks which language you translate *from*, downloads that pack (60–300 MB) |
| Speech model | downloads Whisper base (~145 MB) for voice questions |
| macOS permissions | opens the right System Settings page |

You can reopen it any time from the tray menu → **Setup…**.

## 5. macOS permissions (important)

macOS gives these permissions to **the app you start BOX BOX from**, usually **Terminal**. Start
BOX BOX from the macOS **Terminal app** (not from an editor's built-in terminal), then in
**System Settings → Privacy & Security**:

1. **Accessibility**: turn on **Terminal** (needed for the hotkey)
2. **Input Monitoring**: turn on **Terminal** (also needed for the hotkey)
3. **Screen Recording** (called "Screen & System Audio Recording"): turn on **Terminal**
4. **Microphone**: macOS asks the first time you hold Space to talk; click **Allow**

If Terminal is not in a list, click **+** and choose *Applications → Utilities → Terminal*.
**After changing a permission, quit Terminal completely (Cmd+Q), reopen it and start BOX BOX again.**

Windows needs no extra permissions (Windows may ask for microphone access the first time).

## 6. Using it

| | macOS | Windows |
|---|---|---|
| **Hotkey** (default) | **Control + Option + B** | **Ctrl + Alt + B** |

1. Press the hotkey. The screen freezes and dims; a toolbar appears at the top:
   **Box (B)**, **Full screen (F)**, **Cancel (Esc)**.
2. **Box:** drag a rectangle (release to confirm). **Full screen:** press F.
3. Pick a chip next to the selection:
   - **Copy text**: copies only the text in the box
   - **Translate**: into your target language (default English)
   - **Describe**: describes the picture
   - **Ask**: type a question and press Enter, or **hold Space** (or the 🎤 button) and speak,
     then release. Your words appear in the box to edit; press Enter to send.
4. The bubble shows what it's doing ("Translating…", "Copied") and then the answer.
   Use **Copy** to copy the answer, and ask follow-up questions about the same capture in the bubble.
5. **🔇/🔈** in the bubble (or *Voice reply* in the tray menu) turns the spoken answer on/off.
6. **Esc** or a click outside closes everything and stops any work or speech.

Examples for **Ask**: "translate this and copy it", "what does this say?", "summarize this",
"what is in this picture?", "which model car is this?".

## 7. Settings

Tray menu → **Settings…**: hotkey, default mode (box/full), *Translate into* language,
**text script**, agent model, image model, answer length (short/detailed), voice reply, and
**a voice that matches the answer's language**.

**Text script:** the built-in OCR reads Latin, Chinese and Japanese. To read **Cyrillic (Russian,
Ukrainian…), Korean, Arabic, Devanagari (Hindi…), Greek or Thai**, pick it here; Setup… then offers
a one-time download of that script's model (about 8–13 MB). The answer's language also picks a
matching installed voice for spoken replies (French answers in a French voice, and so on). Changes apply immediately and are saved
in `~/.box_box/settings.json`. Logs are in `~/.box_box/logs/box_box.log`.

### Image model choice

| Image model | Good at | Speed per new image | Memory |
|---|---|---|---|
| `qwen2.5vl:3b` (default) | specific questions ("which car?", "what does the price say?") | ~20–30 s | ~3 GB |
| `moondream` | quick general descriptions | ~5 s | ~1.2 GB |

Only one Ollama model is kept in memory at a time; switching between answering and looking at an
image reloads a model (a few seconds).

## 8. Tests and evaluation

Unit tests (no Ollama or models needed):

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
```

Evaluation with the real models on the screenshot set in `eval/cases.json` (needs Ollama, both
models and the Spanish→English and French→English packs; takes ~10–15 min). It reports
accuracy, tools used and time per request, and writes `eval/report.md`:

```bash
.venv/bin/python scripts/eval.py
```

Only some cases: `--actions copy,translate` or `--ids spanish`. Add your own screenshots by putting
the image in `eval/` and adding a case to `eval/cases.json`.

Full benchmark (models, OCR, design ablations, charts): see [docs/BENCHMARK.md](docs/BENCHMARK.md)
(`pip install -r requirements-dev.txt`, then `scripts/make_bench.py`, `scripts/benchmark.py`,
`scripts/plot_benchmark.py`).

OCR for other scripts (downloads the script models, renders test sentences):
`scripts/run_ocr_scripts_check.py`. Recording a demo GIF: [docs/DEMO.md](docs/DEMO.md).

macOS-only checks without microphone/speakers: `scripts/run_voice_check.py` (speech-to-text) and
`scripts/run_tts_check.py` (spoken-reply timing).

## 9. Troubleshooting

- **The hotkey does nothing**: check both Accessibility *and* Input Monitoring for Terminal, then
  quit Terminal (Cmd+Q) and restart. The log says "Hotkey registered" when it works.
- **Black or empty capture / "Screen Recording needed"**: allow Screen Recording for Terminal, restart.
- **"Ollama is not running"**: open the Ollama app. **"… is not installed. Run: ollama pull …"**:
  run that command, or use Setup….
- **Slow answers / "Thinking… 40 s"** on 8 GB machines: close other big apps (browsers), or choose
  `moondream` as image model. The first request after starting loads the model (a few seconds).
- **Download errors about certificates (SSL)** on macOS: BOX BOX's own downloads handle this; for
  other tools run *Applications → Python 3.x → Install Certificates.command* once.
- **"Didn't catch that"**: speak a bit longer and closer to the mic, then release Space.
- **Stop the app**: tray menu → *Quit BOX BOX*, or Ctrl+C in the terminal.

## 10. Architecture

```mermaid
flowchart LR
    K[Hotkey] --> O[Frozen overlay + box] --> C{Chips / Ask / voice}
    C -->|Copy · Translate| T["Tools: OCR · Argos"]
    C -->|Ask| A[Agent loop] -->|tool calls| L[("Ollama: qwen2.5:3b")]
    A --> T
    C -->|Describe · picture questions| V[("Ollama: qwen2.5vl:3b")]
    T --> B[Answer bubble] --> S[Spoken reply]
    A --> B
```

Details, the state machine and the agent loop step by step: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 11. Project layout

`main.py` (start + wiring) · `controller.py` (state machine) · `overlay.py`, `chips.py`,
`bubble.py` (UI) · `capture.py` · `tools/` (read_text, translate, describe_image,
copy_to_clipboard) · `agent.py`, `llm.py`, `prompts.py` · `voice_input.py` · `tts.py` ·
`setup_check.py`, `setup_window.py`, `settings_window.py` · `tests/` · `eval/` · `scripts/`.
See `CLAUDE.md` for design decisions.
