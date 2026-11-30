# BOX BOX

[![tests](https://github.com/mvskpranav11/box-box/actions/workflows/tests.yml/badge.svg)](https://github.com/mvskpranav11/box-box/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Draw a box around anything on your screen and ask about it, fully offline.**

Press a hotkey and the screen freezes. Box a paragraph, a photo or a menu, then **copy the text**,
**translate** it, **describe** the picture, or **ask** a question by typing or speaking. The
answer shows up in a small bubble and can be read aloud.

Nothing leaves your computer: OCR, translation, speech and two small local models run on the
machine through [Ollama](https://ollama.com). It runs comfortably on an 8 GB laptop.

| | |
|---|---|
| 📋 **Copy text** | OCR only what's inside the box, in reading order, columns included |
| 🌍 **Translate** | offline translation; detects the source language |
| 🖼️ **Describe / ask about images** | "which car is this?" → *"The car in the picture is a BMW M3."* |
| 💬 **Ask** | a local agent (qwen2.5:3b) that chains tools: *"translate this and copy it"* |
| 🎤 **Voice** | hold Space to ask; answers can be spoken, in a voice that matches their language |
| 🔤 **Scripts** | Latin, Chinese and Japanese built in; Cyrillic, Korean, Arabic, Hindi, Greek and Thai as small downloads |

## Results

Measured on an 8 GB MacBook Air ([full benchmark](docs/BENCHMARK.md)):

- **Tool-call design:** letting the model pick short options instead of writing text into tool
  calls made "translate and copy" **2.8× faster**, and correct copies went from **17% to 100%**.
- **OCR tuning:** character errors went from **3.0% to 0.04%**, OCR got **2× faster**, and RAM dropped by a third.
- **Model size:** on 8 GB, **qwen2.5:3b beat qwen2.5:7b**: 93% vs 80% correct answers, at 2.7× lower latency.

## Quick start

You need macOS 13+ or Windows 10/11, **Python 3.13** ([download](https://www.python.org/downloads/)),
**[Ollama](https://ollama.com/download)** (open it once after installing), and about 10 GB of disk.

```bash
ollama pull qwen2.5:3b
```
```bash
ollama pull qwen2.5vl:3b
```
```bash
git clone https://github.com/mvskpranav11/box-box.git && cd box-box
```
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```
```bash
.venv/bin/python main.py
```

On Windows, use `py -3 -m venv .venv`, then `.venv\Scripts\pip install -r requirements.txt` and
`.venv\Scripts\python main.py`.

A **B** icon appears in the menu bar (or system tray), and a **Setup** window checks Ollama, the
models and the permissions. Anything missing gets a button that fixes it, and nothing downloads
until you press one. The first start takes about 20 s; after that, a few seconds.

### macOS permissions
macOS grants these to the app you start BOX BOX from, so use the **Terminal** app. In
**System Settings → Privacy & Security**, turn Terminal on under **Accessibility**, **Input Monitoring**
(both needed for the hotkey) and **Screen Recording**. Microphone access is asked for the first
time you talk. After changing permissions, quit Terminal (Cmd+Q) and start again.

## Using it

**Hotkey:** **Control + Option + B** on macOS, **Ctrl + Alt + B** on Windows.

1. Press the hotkey, then **drag a box** (or press **F** for the full screen).
2. Choose **Copy text**, **Translate**, **Describe** or **Ask**.
3. For **Ask**, type a question and press Enter, or **hold Space** and speak. Your words land in the box so you can fix them first.
4. Ask follow-ups in the bubble. **Esc** or a click outside closes everything.

Try: *"translate this and copy it"*, *"summarize this"*, *"what is the total?"*, *"what's in this picture?"*

**Settings** (tray menu → Settings…) covers the hotkey, the language to translate into, the
text script, the models, answer length and spoken replies.

| Image model | Good at | First question on a new image | Memory |
|---|---|---|---|
| `qwen2.5vl:3b` (default) | specific questions | ~15 s (follow-ups < 1 s) | ~3 GB |
| `moondream` | quick general descriptions | ~3 s | ~1.2 GB |

<details>
<summary><b>Troubleshooting</b></summary>

- **The hotkey does nothing:** turn on *both* Accessibility and Input Monitoring for Terminal, then quit Terminal (Cmd+Q) and restart.
- **"Screen Recording needed" or a black capture:** allow Screen Recording for Terminal and restart.
- **"Ollama is not running":** open the Ollama app. **"… not installed. Run: ollama pull …":** run that command, or use Setup….
- **Slow on an 8 GB machine:** close other heavy apps such as browsers, or switch the image model to `moondream`.
- **"Didn't catch that":** speak a little longer, then release Space.
- Logs are in `~/.box_box/logs/box_box.log` and settings in `~/.box_box/settings.json`.
</details>

## How it works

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

**Stack:** Python, PySide6 (Qt), Ollama (qwen2.5:3b, qwen2.5vl:3b), RapidOCR, Argos Translate,
faster-whisper, and macOS speech (pyttsx3 on Windows).

More detail: [architecture](docs/ARCHITECTURE.md) (state machine and agent loop) and
[benchmark](docs/BENCHMARK.md) (method, ablations, limitations).

## Development

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
```

Around 290 unit tests run without Ollama or any models, and **CI runs them on macOS and Windows**
on every push.

Evaluation and benchmarks use the real models:
- `scripts/eval.py`: regression cases
- `scripts/benchmark.py`, then `scripts/plot_benchmark.py`: the full benchmark (needs `requirements-dev.txt`)
- `scripts/run_ocr_scripts_check.py`: OCR on other scripts

Recording a demo: [docs/DEMO.md](docs/DEMO.md).

## How this was built

I built BOX BOX with an AI coding assistant (Claude) as a pair programmer. Commits it co-wrote
carry a `Co-Authored-By` line. I set the goal and constraints (offline, 8 GB laptop, macOS and
Windows), reviewed and approved each phase after trying it on my own Mac, and made the product
and design calls. For example:
- local Ollama models over a cloud API
- the frozen-screen overlay
- qwen2.5vl after comparing it against moondream
- short-choice tool schemas after we traced why answers stalled
- which features to keep or drop

The benchmark exists to check those decisions with numbers.

## License

[MIT](LICENSE)
