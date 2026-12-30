# Ma AI Assistant 🤖

A Jarvis-like personal assistant for your PC — animated arc-reactor HUD,
voice in and out, real memory, reminders, and an optional Gemini brain.
Text mode always works, even with no mic, no speakers and no internet.

## What it can do

- **Jarvis HUD** — dark glass window with a realistic arc-reactor orb that
  breathes when idle, ripples while listening, spins while thinking and
  pulses while speaking. Chat transcript, quick-action chips, drag by the
  header, always-on-top toggle.
- **Voice** — say **"hey ma"** then your command. Clear queued speech
  (best Windows voice auto-picked, sentence-chunked, interruptible —
  press the mic to barge in). Speech recognition defaults to **en-IN**
  with cached room calibration and typo-tolerant command matching, so
  "wether in hyderabad" still works.
- **Memory** — "remember that my favourite colour is blue" →
  "what is my favourite colour". Notes, todos, reminders and timers are
  saved in SQLite and survive restarts. Destructive actions ask first.
- **Skills** — time/date, weather (no API key), safe calculator, unit
  conversion, open sites/apps (allowlist only, no shell injection),
  YouTube/music search, media keys, volume (Windows), screenshot,
  system info, jokes and quotes.
- **Brain** — fast local intents first. Add a free `GEMINI_API_KEY` for
  full AI chat; without it, knowledge questions fall back to
  DuckDuckGo/Wikipedia, and offline it says so honestly.

## Run it (Windows + VS Code)

```powershell
git clone https://github.com/Nayeem3392/Ma_AI_Assistant.git
cd Ma_AI_Assistant
code .
```

In the VS Code terminal (**Ctrl + `**):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python ma_galaxy.py
```

That opens the HUD. For voice, media keys and volume:

```powershell
pip install -r requirements-windows.txt
python ma_galaxy.py --voice
```

Other modes:

```powershell
python -m ma --text              # terminal chat
python -m ma --hud               # HUD window
python -m ma what time is it     # one-shot command
```

## Setup (.env)

Copy `.env.example` to `.env`. Everything is optional:

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Free key from https://aistudio.google.com/apikey — unlocks AI chat |
| `MA_USER_NAME` | Your name, for greetings |
| `MA_CITY` | Default city for "weather" |
| `MA_STT_LANGUAGE` | Speech recognition language (default `en-IN`) |
| `MA_TTS_RATE` / `MA_TTS_VOICE` | Speech speed / preferred voice name |

## Commands to try

`help` · `weather in Hyderabad` · `calculate 15 percent of 2400` ·
`convert 5 km to miles` · `remember that my exam is on Monday` ·
`add todo finish assignment` · `remind me in 10 minutes to drink water` ·
`remind me at 5 pm to call mom` · `play lofi beats` · `open github` ·
`volume 40` · `system info` · `tell me a joke` · `who is Alan Turing`

## Project layout

```
ma_galaxy.py        thin launcher (backward compatible)
ma/
  brain.py          intent router + fuzzy command correction + confirmations
  memory.py         SQLite facts / notes / todos / reminders / history
  skills.py         safe actions (allowlisted sites & apps, media, volume)
  knowledge.py      Gemini -> DuckDuckGo -> Wikipedia -> honest offline
  calc.py           safe AST calculator + unit conversion
  voice.py          queued interruptible TTS + calibrated STT
  hud.py            arc-reactor HUD (Tkinter, ~60 fps, never freezes)
  cli.py            --text / --voice / --hud
tests/test_ma.py    headless tests (no Windows/mic/network needed)
```

## Tests

```powershell
pip install pytest
pytest -q
```
