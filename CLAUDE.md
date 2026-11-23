# BOX BOX — project notes for Claude

Desktop AI agent: hotkey → frozen screenshot → box/full selection → ask by voice/text →
Claude answers (with tools) in a floating bubble. Full spec lives in the original brief;
this file tracks conventions, decisions and status.

## Workflow rules (from the user)
- Each phase: post a plan, STOP for OK; build only that phase; run app + tests; commit
  "Phase N: <summary>"; update this file; post the checkpoint report; STOP until "approved".
- No new features/deps/refactors outside the approved plan without asking.
- Ambiguity or library trouble on the user's OS → stop and ask with 2–3 options.

## Run / test
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
```
- `BOX_BOX_HOME=<dir>` overrides `~/.box_box` (settings + logs) for dev/tests.
- Logs: `~/.box_box/logs/box_box.log` (rotating, keys redacted).

## Conventions
- Python 3.13 venv (user's machine: macOS, Apple Silicon). Type hints, docstrings, small functions.
- No global mutable state outside config. Qt UI on the main thread only; pynput callbacks only
  emit Qt signals; blocking work (key validation, later Whisper/LLM/TTS) runs in QThreads.
- Never log/print/commit an API key. `logging_setup.RedactingFormatter` masks `sk-ant-…`.
- Tests never touch the real API or keychain (`fake_keyring` fixture, mocked client factory).

## Modules (Phase 1)
- `main.py` startup + `BoxBoxApp` wiring; `config.py` Settings JSON; `api_key.py` keychain/env/validate;
  `key_dialog.py` setup dialog; `hotkey.py` parse + `HotkeyMatcher` + pynput `HotkeyListener`;
  `tray.py` menu; `controller.py` state machine (full transition table, Phase 1 only logs hotkey);
  `logging_setup.py`.

## Decisions
- Key validation = `client.models.list(limit=1)` (authenticated, no tokens). 401/403 → invalid;
  connection error → "can't reach Anthropic". At startup a network error keeps the saved key.
- Key sources: keychain (service `box_box`, user `anthropic_api_key`) first, then
  `ANTHROPIC_API_KEY` env / `.env` (dev only). Key code kept out of config.py.
- Hotkey settings string: `ctrl+option+b` on macOS, `ctrl+alt+b` elsewhere (aliases accepted).
  Trigger key matched by virtual key code (macOS Option+B types "∫"); char fallback on Linux.
  Exact modifier set required; auto-repeat fires once.
- macOS: Accessibility permission checked via `AXIsProcessTrusted`; if missing → tray message
  + hotkey dialog (per spec). Dock icon hidden via pyobjc-core (`NSApplication` accessory policy).
- Tray icon drawn in code (template image on macOS); no binary asset.
- Cancelling the key dialog on first launch exits the app.

## Status
- Phase 1 (skeleton): built, awaiting user approval.
