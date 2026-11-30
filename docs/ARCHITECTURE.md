# BOX BOX architecture

BOX BOX is a single Python process (PySide6/Qt) that talks to **Ollama** on the same machine.
Everything else (OCR, translation, speech-to-text, speech) runs inside the process, offline.

## Components

```mermaid
flowchart LR
    subgraph UI["Qt main thread (UI)"]
        HK["hotkey.py<br/>global hotkey (pynput)"]
        TR["tray.py<br/>menu bar / tray"]
        OV["overlay.py<br/>frozen screen + box"]
        CH["chips.py<br/>Copy · Translate · Describe · Ask"]
        BU["bubble.py<br/>steps · answer · question box · mic · 🔈"]
        CO["controller.py<br/>state machine + session"]
        SP["tts.py Speaker<br/>sentence queue"]
    end
    subgraph W["Worker threads (QThread)"]
        AG["agent.py<br/>tool-calling loop + guards"]
        TO["tools/<br/>read_text · translate ·<br/>describe_image · copy_to_clipboard"]
        VI["voice_input.py<br/>record + transcribe"]
    end
    subgraph E["Local engines"]
        OCR["RapidOCR (ONNX)"]
        ARG["Argos Translate"]
        WH["faster-whisper"]
        TTS["macOS speech / pyttsx3"]
    end
    OL[("Ollama<br/>qwen2.5:3b agent<br/>qwen2.5vl:3b images")]

    HK -- signal --> CO
    TR --> CO
    CO --> OV --> CH --> CO
    CO --> BU
    CO -- starts --> AG
    CO -- starts --> TO
    CO -- starts --> VI
    AG --> TO
    AG -- chat + tool calls --> OL
    TO --> OCR
    TO --> ARG
    TO -- image --> OL
    VI --> WH
    CO --> SP --> TTS
```

**Rules that keep it responsive:**
- **pynput callbacks only emit Qt signals.** Everything UI-related happens on the main thread.
- **Blocking work runs in `TaskWorker` threads:** OCR, the agent loop, Whisper and downloads. Workers report back through Qt signals, and a result is applied only if its session is still the current one. That's why Esc can drop everything at once.
- **Clipboard writes are sent to the main thread** through a signal (`ClipboardBridge`).
- **Only one Ollama model is in memory at a time.** The agent and image models unload each other, which matters on 8 GB machines.

## State machine

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> SELECTING: hotkey, screenshot + overlay
    SELECTING --> CHOOSING: box or full screen, OCR starts
    CHOOSING --> ACTING: chip, no LLM
    CHOOSING --> THINKING: Ask / voice question
    THINKING --> ACTING: tool call
    ACTING --> THINKING: tool result
    THINKING --> ANSWERING: answer streams
    ACTING --> ANSWERING: chip result
    ANSWERING --> CHOOSING: follow-up or another chip
    SELECTING --> IDLE: Esc
    CHOOSING --> IDLE: Esc or click outside
    THINKING --> IDLE: Esc
    ACTING --> IDLE: Esc
    ANSWERING --> IDLE: Esc or click outside
```

Every transition is logged; disallowed transitions raise an error (unit-tested).

## The agent loop: "translate this and copy it"

```mermaid
sequenceDiagram
    autonumber
    participant U as You
    participant C as Controller
    participant A as Agent (worker)
    participant Q as qwen2.5:3b (Ollama)
    participant T as Tools
    U->>C: Ask "translate this and copy it"
    C->>A: run question, OCR text already in the prompt
    A->>Q: system prompt + OCR + tools with short-choice schemas
    Q-->>A: translate, what = text
    A->>A: guards check the request, drop target_language unless named
    A->>T: translate the OCR text with Argos, offline
    T-->>A: English translation
    A->>Q: tool result
    Q-->>A: copy_to_clipboard, what = translation
    A->>T: copy the translation, the code supplies the text
    T-->>C: clipboard write on the main thread
    A-->>C: Copied the translation, 3 lines. Turn ends, no extra model call
```

Why the tools take **short choices** (`what: text | translation | answer`) instead of the text
itself: when the 3B model had to write the text into tool arguments, "translate and copy" took
15.7 s at the median and copied the right text only 1 in 6 times. With short choices it took
5.5 s and was right 6 in 6. See [BENCHMARK.md](BENCHMARK.md).

## Where things live

| Path | What |
|---|---|
| `main.py` | startup, wiring, tray actions, Ctrl+C handling |
| `controller.py` | state machine, session, workers, speech queue |
| `capture.py`, `overlay.py` | screenshot of the screen under the mouse, frozen overlay, box selection |
| `chips.py`, `bubble.py` | chip panel and actions, answer bubble |
| `tools/` | the four tools (`base.py` has the Tool class, schema checks and the per-capture `Session`) |
| `agent.py`, `llm.py`, `prompts.py` | agent loop + guards, Ollama provider, prompts |
| `voice_input.py`, `tts.py` | push-to-talk + Whisper, spoken replies |
| `setup_check.py`, `setup_window.py`, `settings_window.py` | first-run checklist, downloads, settings |
| `scripts/` | eval, benchmark, charts, sample generators, voice/TTS checks |
| `tests/` | unit tests, run in CI on macOS and Windows |
