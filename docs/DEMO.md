# Recording the BOX BOX demo GIF

A short GIF at the top of the README shows what BOX BOX does in seconds, which matters more to a
visitor than any paragraph. Aim for **45–60 seconds**.

## Before you record
1. **Close or hide anything private:** email, chats, notifications (turn on *Do Not Disturb*), and your desktop files. The recording shows your screen.
2. Start Ollama and BOX BOX (`.venv/bin/python main.py`) and **warm the models up**. Ask one
   question and one picture question first, so the recording doesn't include loading time.
3. Open some content to use, for example:
   - a page with a **Spanish or French paragraph** (a news site or Wikipedia in that language)
   - an **English article**
   - a **photo** (a car, a landmark, food)
4. Optional: turn on **Voice reply** in the tray menu. The GIF has no sound, but the 🔈 shows it's on.

## Shot list (about 50 s)
| # | Do | Shows |
|---|---|---|
| 1 | Press **Control+Option+B**, drag a box around the Spanish paragraph | frozen screen, red box, chips |
| 2 | Click **Translate** | step line, then the English translation |
| 3 | Click **Ask**, type `translate this and copy it`, press Enter | the agent: Translating… → Copying… → **Copied** |
| 4 | Esc, open a text editor, **paste** | only the clean translation is on the clipboard |
| 5 | Hotkey, box the English article, **Ask** `summarize this` | a streamed short answer |
| 6 | Hotkey, box the photo, **Ask** `what is in this picture?` (or *which car is this?*) | image understanding |
| 7 | Hotkey, box any text, **hold Space**, say "what does this say?", release, press Enter | voice question |
| 8 | Press **Esc** | everything closes instantly |

Pause about 1 second after each answer appears so viewers can read it.

## Record
1. Press **Cmd+Shift+5**, choose **Record Selected Portion** (or the entire screen), then **Options →
   Show Mouse Clicks**, then **Record**.
2. Do the shot list, then click the **stop** button in the menu bar.
3. macOS saves a `.mov` on your Desktop.

## Convert to a GIF

```bash
.venv/bin/python scripts/make_gif.py ~/Desktop/"Screen Recording.mov" docs/demo.gif --width 960 --fps 10
```

- Trim the start and end with `--start 2 --end 55` (seconds).
- If the GIF is over about 10 MB, use `--width 800 --fps 8`. GitHub shows large GIFs slowly.

## Add it to the README
Look at `docs/demo.gif` first. **You decide whether it goes public**, since it's your screen. Then
add this line under the title in `README.md`:

```markdown
![BOX BOX demo](docs/demo.gif)
```
