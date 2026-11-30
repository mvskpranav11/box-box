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
.venv/bin/python scripts/eval.py             # real engines on eval/cases.json → eval/report.md
.venv/bin/python scripts/run_voice_check.py  # real Whisper on `say` audio (macOS)
.venv/bin/python scripts/run_tts_check.py    # spoken-reply timing, silent (macOS)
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
  `HotkeyListener`; `tray.py` menu; `controller.py` state machine + session flow (side effects
  injected via `Services`); `logging_setup.py`.
- Phase 2: `capture.py` (mss grab of the screen under the cursor, `Rect` geometry helpers,
  monitor matching, crop, `save_debug`, macOS Screen Recording check); `overlay.py` (frozen
  dimmed screenshot, toolbar, box drag, `Selection`).
- Phase 3: `utils/image.py` (15% padding, ≤1280 px for vision, PNG); `tools/` (`base.py`: Tool ABC,
  mini schema validator, `Session` = capture + cached OCR + cancel + clipboard, `run_tool` logs/never
  crashes; `read_text.py`, `translate.py`, `describe_image.py`, `copy_to_clipboard.py`);
  `chips.py` (panel, placement, chip actions → `ChipOutcome`); `bubble.py` (step line, streamed
  answer, Copy, offer button + progress, placement); `workers.py` (`TaskWorker` QThread);
  `setup_check.py` also checks/downloads Argos packs; `samples/` + `scripts/make_samples.py`,
  `scripts/run_samples.py` (real engines on 5 samples).
- Phase 4: `llm.py` (`ChatProvider` protocol, `OllamaProvider` streaming + tool calls,
  `unload_other_models`); `prompts.py` (system prompt, OCR ≤4000 chars, correction/final msgs);
  `agent.py` (loop + guards); bubble question box (Enter sends, mic disabled until Phase 5);
  controller `ask()` + `_apply_phase`; `scripts/run_agent_eval.py` (real qwen on samples).
- Phase 5: `voice_input.py` (`Recorder` sounddevice at device rate → resample to 16 kHz,
  `Transcriber` faster-whisper base int8 CPU local_files_only, pure helpers); push-to-talk in
  bubble (mic press/hold, Space in EMPTY question box) and overlay (Space on backdrop);
  controller `start_talk`/`stop_talk`/`_on_heard`; `setup_check` speech-model check + download;
  `scripts/run_voice_check.py` (macOS `say` → real Whisper).
- Phase 6: `tts.py` (`SentenceSplitter`, `clean_for_speech`, `copy_phrase`, backends
  `NSSpeechBackend`/`SayBackend`/`Pyttsx3Backend`, `make_backend`, `Speaker` queue on the main
  thread with a 40 ms QTimer); bubble 🔈/🔇 toggle; tray "Voice reply"; controller `_speak_*`;
  `scripts/run_tts_check.py` (silent latency check).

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
- Coordinates: "logical" = Qt points relative to the captured screen; image px = logical × scale.
  Scale is measured (image width / screen width), not taken from devicePixelRatio. Crops round
  outward (≤1 px extra per side at fractional scales).
- macOS Retina: mss defaults to 1x; `capture.enable_native_resolution()` clears
  `mss.darwin.IMAGE_OPTIONS`'s nominal-resolution flag at startup → full 2x captures (user chose this).
- Monitor matching: mss = points on macOS, physical px on Windows; Qt keeps native top-left and
  scales size → match size at 1x or dpr and position at either (unit-tested, Windows untested live).
- Overlay on macOS: no Qt.Tool flag; NSWindow level 1000 + canJoinAllSpaces|fullScreenAuxiliary via
  pyobjc, app activated so B/F/Esc reach it. Windows: Qt.Tool (no taskbar button).
- Screenshot is taken on the main thread (~100–250 ms) because the overlay needs it immediately.
- Last-used mode saved to settings.default_mode on each selection.
- Debug captures: `./debug/<time>_full.png` (red box drawn) + `_crop.png`, always saved in Phase 2.
- Missing Screen Recording permission → CGRequestScreenCaptureAccess + tray message + opens
  the Settings pane; stays IDLE.
- OCR: `rapidocr` 3.10 + `onnxruntime` (user chose over legacy rapidocr-onnxruntime); models bundled
  (Latin + Chinese only). `Det.limit_type=max, limit_side_len=1536` (default upscaled small crops:
  ~2x RAM) and onnxruntime `enable_mem_pattern=False` (patched in; RAM grew per new shape).
  Loaded once at startup in a worker. Box mode OCRs the padded crop, keeps lines whose centre is
  inside the box. Reading order = recursive XY-cut; vertical cuts only between prose columns.
  Noise filter: no alphanumerics, or ≤2 chars with score < 0.9 (shapes read as "1"/"O").
- Translation: Argos 1.11 (+torch/spaCy/Stanza deps, user accepted). `ARGOS_CHUNK_TYPE=MINISBD`
  is forced because Stanza fetches resources.json from GitHub on every load (breaks offline).
  Pack download is our own (urllib + certifi + User-Agent "box-box/…": python.org Python lacks
  certs; the pack server 403s Python's default UA), then `install_from_path`. The MiniSBD sentence
  model is also fetched by us (`setup_check.ensure_sentence_model`): MiniSBD's own urlretrieve has
  no certs. `ArgosTranslator.translate` calls it first (no-op if present; repairs half installs).
  Failed downloads hide the progress bar and offer "Retry download".
  Installed pairs read from package metadata.json (no heavy import). Route: direct, else via en.
  langdetect seeded (0); codes mapped (zh-cn→zh, zh-tw→zt, no→nb).
- Vision model = `settings.vision_model`, default **qwen2.5vl:3b** (user chose after a comparison:
  answers focused questions — "BMW M3" for a car photo, "6 €" from a menu — where moondream returned
  nothing; but ~20–30 s per new image vs 4–7 s, ~3.0 GB in Ollama vs 1.2 GB; peak total ≈ 4.1 GB,
  just over the ~4 GB target). `moondream` stays selectable for speed/RAM. qwen2.5vl has no tool
  calling, so qwen2.5:3b remains the agent. Prompt: plain "Describe this image." for moondream,
  "…in two or three sentences." for others. `samples/car.png` is local only (gitignored).
- moondream: prompt must stay plain ("Describe this image." / the raw question) — longer
  instructions garbled the output. It returns an EMPTY answer to most specific questions
  ("What model of car…", "What color is…"), so describe_image retries with "Describe this image."
  when the reply has < 4 words and tells the agent it is a general description. num_predict 160, trimmed to the last full sentence,
  keep_alive 30s. Errors map to "Ollama is not running" / "ollama pull moondream".
- UI: the frozen overlay stays up as the backdrop after selection (user chose); chips and bubble are
  its child widgets; Esc or a click on the backdrop cancels. Chips below the box (flip above);
  full screen → chips bottom-centre, bubble bottom-right. Ask chip disabled until Phase 4.
- Clipboard writes go through `ClipboardBridge` (signal → main thread). Bubble Copy copies payload.
- Workers report through Qt signals; results are applied only if their Session is still current.
- `./debug` saving is opt-in: `BOX_BOX_DEBUG=1`.
- Agent (qwen2.5:3b, temp 0.2, keep_alive 5m): one tool per step (extra parallel calls dropped),
  max 4 steps then a no-tools final call; invalid call (bad JSON / schema / unknown tool / tool
  call written as text) → one correction retry, then no tools. Phases THINKING/ACTING/ANSWERING
  come from the worker; controller applies only allowed transitions.
- read_text is NOT offered to the model when OCR text is in the prompt (user chose option A);
  so "translate this and copy it" = translate → copy.
- Agent-facing tool schemas use short choices, never long text (user chose option A after the
  "stuck on Thinking…" bug: qwen wrote the whole paragraph into tool args, ~576 tokens ≈ 41 s):
  translate {what: text|answer, target_language?}, copy_to_clipboard {what: translation|text|answer};
  the agent fills in the real text. A *required* `what` is needed — with no text field qwen invented
  one anyway. Extra fields the model adds are dropped (`normalize_args`). Chips still call tools
  with full text (`tools/*` schemas unchanged).
- A successful copy ends the agent turn with "Copied the <translation|text|answer> (N lines)" +
  preview — no final model call (it echoed the text).
- Code guards (3B model ignored prompt rules in testing): copy only if the message asks to copy;
  translate only if it asks to translate / names a language; target_language dropped unless a
  language is named; copy "text" right after translating in the same question → the translation.
  `Session.last_translation` (set by the Translate chip and the agent) feeds "copy the translation".
- Bubble step lines ending in "…" show elapsed seconds after 2 s; "Loading the model…" when the
  Ollama model isn't in memory yet (`llm.is_loaded`).
- OCR: `Global.use_cls=False` — the 180° direction classifier flipped long upright lines and
  garbled them (found with samples/6_french_long_paragraph.png).
- One Ollama model in memory: qwen and moondream unload the other (keep_alive=0) before running.
- Session.history keeps user/assistant turns for follow-ups (same capture + OCR).
- Voice: transcript goes into the question box (editable), never auto-sent. Space only records when
  the question box is empty (or on the backdrop); with text present it types. Auto-repeat ignored;
  30 s cap. Esc stops recording. All-zero audio = macOS mic permission denied → message.
  Silence/short (<0.3 s, RMS < 0.003) or empty transcript → "Didn't catch that". No input device →
  mic greyed out, typing only. Whisper model in ~/.box_box/models/whisper-base (~142 MB), loaded
  once at startup if present; downloaded on demand from Hugging Face (certifi downloader).
  PyAV 19 breaks faster-whisper's `decode_audio` (file input) — unused by the app.
- TTS (user chose revised option A): macOS = `NSSpeechSynthesizer` in-process (pyobjc Cocoa,
  already installed; ~20 ms/sentence, non-blocking; deprecated by Apple but works on macOS 27),
  fallback `say` (~1.1 s/sentence). pyttsx3 only on Windows/Linux (`sys_platform != "darwin"`):
  on macOS it was silent from a worker thread and blocked the UI on the main thread, and pulls
  ~150 pyobjc packages. Spoken: agent answers (streamed, first sentence as soon as complete),
  Translate/Describe results; Copy says only "Copied, N lines"; step lines never. A trailing half
  sentence that the final (trimmed) answer dropped is not spoken. Speech stops on Esc / click
  outside / new chip or question / push-to-talk / toggle off / quit. `voice_reply` default off,
  saved from bubble or tray toggle.
- Phase 7: `setup_window.py` (checklist from pure `setup_check.setup_items(SetupFacts)`; Fix
  buttons: Ollama URL, `pull_model` via `ollama.Client.pull(stream=True)`, speech model, language
  pack (asks source language), macOS panes; opens on first run, on startup problems, on setup
  errors during requests, and from tray "Setup…"). `settings_window.py` (`apply_form` pure;
  "Settings…" applies live: hotkey listener, engines' model names, voice, mode). Tray menu: Voice
  reply, Settings…, Setup…, Quit ("Hotkey…" moved into Settings; the hotkey-failure prompt stays).
- Errors during requests that mean "Ollama down / model missing / Ollama stopped responding"
  (`controller.is_setup_error`) → tray notification + Setup window. Mid-stream httpx errors map
  to "Ollama stopped responding…".
- Eval: `scripts/eval.py` + `eval/cases.json` (26 cases; `optional` = skipped if image missing,
  `quality_only` = reported, not scored) replaced run_samples.py / run_agent_eval.py.
- Phase 8 (CI): public repo github.com/mvskpranav11/box-box; `.github/workflows/tests.yml` runs
  pytest offscreen on macos-latest + windows-latest, Python 3.13 only (user's choice after the
  macOS 3.11 job was repeatedly cancelled for lack of GitHub macOS runners), on push/PR (pip cache).
  Windows: 266 passed, 2 skipped (SIGINT test — os.kill(SIGINT) terminates on Windows; Retina
  capture test). Commit email = GitHub noreply (history rewritten before first push; local
  backup branch `backup-before-email-rewrite`, never pushed). CI covers unit tests only — the
  live hotkey/capture/voice/TTS on Windows are still hand-untested.
- Phase 9 (benchmark): `scripts/make_bench.py` (72 generated images, seed 7, committed),
  `scripts/bench_metrics.py` (CER, chrF, pure), `scripts/benchmark.py` (suites ocr/translate/agent/
  vision/schema/guards/readtext, one process per variant, cached in bench/results, `--rescore`),
  `scripts/plot_benchmark.py` (matplotlib, requirements-dev.txt; dataviz palette slot 1 = shipped),
  `docs/BENCHMARK.md` (write-up). `agent.AgentOptions` (short_schemas/guards/offer_read_text) exist
  only for ablations; defaults = shipped behaviour. Copy "right payload" = whole translation
  (closer to EN ref than to source, ≥60% of ref length); translation quality scored separately.
- Phase 10 (add-ons; Table→CSV dropped by the user): `docs/ARCHITECTURE.md` (Mermaid: components,
  state machine, agent sequence) + overview diagram in README. OCR scripts: setting `ocr_script`
  (config.OCR_SCRIPTS; default = bundled PP-OCRv6 model: Latin/Chinese/Japanese). Others use
  RapidOCR PP-OCRv5 mobile rec models downloaded via our certifi downloader + SHA-256 check
  (URL/SHA read from rapidocr's default_models.yaml) into ~/.box_box/models/ocr; `OcrEngine`
  falls back to built-in if missing; Setup row "Text script". Arabic needs `python-bidi`
  (user approved). Voice per language: setting `voice_by_language` (default on); `tts.pick_voice`
  ranks premium > enhanced > compact > eloquence, home region; default voice kept if answer is in
  its language; language detected once per answer (≥ 20 chars). Demo: `docs/DEMO.md` shot list +
  `scripts/make_gif.py` (PyAV + Pillow, no ffmpeg; Pillow merges identical frames).
- Tray icon drawn in code (template image on macOS); no binary asset.
- Log redaction of `sk-ant-…` strings kept from the earlier build (harmless safety net).
- Phase 1 was first built for a cloud (Anthropic) brief; reworked to offline Ollama — API key,
  keychain, `anthropic`/`keyring`/`python-dotenv` removed.

## Status
- Phase 1 (offline skeleton): approved 2026-11-23.
- Phase 2 (capture + overlay): approved.
- Phase 3 (tools + chips, no LLM): approved.
- Phase 4 (local agent): built; fixed "stuck on Thinking…" (long tool args); vision model now a
  setting (default qwen2.5vl:3b). Approved.
- Phase 5 (voice input): approved.
- Phase 6 (spoken reply): approved.
- Phase 7 (polish + eval): approved 2026-11-30. eval 25/25 (+1 quality-only wrong); fresh clone →
  README steps → 268 tests pass, app starts/quits.
- All phases of the brief are done. Open items: live Windows run untested (unit tests green in CI);
  peak RAM ~4.1–4.4 GB with qwen2.5vl (moondream ~2.5 GB).
- Phase 8 (CI): approved.
- MCP server: dropped by the user.
- Phase 9 (benchmark + write-up): approved; CI matrix trimmed to Python 3.13 on both OSes.
- Phase 10 (architecture doc, OCR scripts, voice per language, demo tooling): built, awaiting approval.
  The demo GIF itself is the user's to record.
