# BOX BOX — project notes for Claude

Free, fully offline desktop AI agent: hotkey → frozen screenshot → Box/Full selection → chips
(Copy text / Translate / Describe / Ask) or a voice/text question → local Ollama agent
(qwen2.5:3b + moondream) with 4 tools → answer in a floating bubble, optional TTS.
No paid APIs or cloud calls at runtime. Full spec lives in the original brief; this file tracks
conventions, decisions and status.

## Workflow rules (from the user)
- Each phase: post a plan, STOP for OK; build only that phase; run app + tests; commit
  "Phase N: <summary>"; update this file; post the checkpoint report; STOP until "approved".
- No new features/deps/refactors outside the approved plan without asking.
- Ambiguity or library trouble on the user's OS → stop and ask with 2–3 options.

## Run / test
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
ollama pull qwen2.5:3b && ollama pull moondream
.venv/bin/python main.py
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
```
- `BOX_BOX_HOME=<dir>` overrides `~/.box_box` (settings + logs) for dev/tests.
- `OLLAMA_HOST=http://127.0.0.1:1` simulates "Ollama down" (the ollama client honours it).
- Logs: `~/.box_box/logs/box_box.log` (rotating). RAM usage logged at DEBUG.

## Conventions
- Python 3.13 venv (user's machine: macOS, Apple Silicon, 8 GB). Must also run on Windows.
  Type hints, docstrings, small functions.
- No global mutable state outside config. Qt UI on the main thread only; pynput callbacks only
  emit Qt signals; blocking work (setup check, later OCR/agent/Whisper/TTS) runs in QThreads.
- Tests never need Ollama: fake clients / injected client factories.

## Modules
- `main.py` startup + `BoxBoxApp` wiring; `config.py` Settings JSON; `setup_check.py` Ollama +
  model check (pure logic + `SetupCheckWorker`); `hotkey.py` parse + `HotkeyMatcher` + pynput
  `HotkeyListener`; `tray.py` menu; `controller.py` state machine; `logging_setup.py`.

## Decisions
- Settings: voice_reply, default_mode, hotkey, target_language ("English"),
  agent_model ("qwen2.5:3b"), answer_length. Unknown/invalid keys → defaults (old `model` key ignored).
- State machine: IDLE→SELECTING→CHOOSING→THINKING⇄ACTING→ANSWERING; chips CHOOSING→ACTING→ANSWERING;
  follow-up ANSWERING→CHOOSING; any→IDLE. Phase 1 hotkey only logs.
- Setup check: `ollama.Client(timeout=5).list()`; `ConnectionError` → "Ollama is not running";
  other errors → "Could not talk to Ollama"; models compared with untagged name = `:latest`.
  Runs at startup and from tray "Check setup"; problems → tray notification + log + menu line.
  Argos language-pack check deferred to Phase 3.
- Hotkey settings string: `ctrl+option+b` on macOS, `ctrl+alt+b` elsewhere (aliases accepted).
  Trigger key matched by virtual key code (macOS Option+B types "∫"); char fallback on Linux.
  Exact modifier set required; auto-repeat fires once.
- macOS: Accessibility permission checked via `AXIsProcessTrusted`; if missing → tray message
  + hotkey dialog (per spec). Dock icon hidden via pyobjc-core (`NSApplication` accessory policy).
- Ctrl+C in the terminal quits cleanly: SIGINT handler + 200 ms no-op QTimer (Qt's C++ loop
  otherwise blocks Python signal handling).
- Tray icon drawn in code (template image on macOS); no binary asset.
- Log redaction of `sk-ant-…` strings kept from the earlier build (harmless safety net).
- Phase 1 was first built for a cloud (Anthropic) brief; reworked to offline Ollama — API key,
  keychain, `anthropic`/`keyring`/`python-dotenv` removed.

## Status
- Phase 1 (offline skeleton): built, awaiting user approval.
