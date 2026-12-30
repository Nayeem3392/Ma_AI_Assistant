# Ma AI Assistant 🤖

A Jarvis-like personal assistant for your PC — animated arc-reactor HUD,
voice in and out, real memory, reminders, and an optional Gemini brain.
Text mode always works, even with no mic, no speakers and no internet.

## What it can do

- **Summon / sleep presence** — Ma lives as a small floating arc-reactor
  orb on your screen (always on top, draggable). Call **"Ma"** or
  **"Jarvis"** — "hey jarvis", "wake up ma", "ma come here" — or click the
  orb, and the full HUD animates in, listening. While asleep only wake
  phrases act; background talk is ignored. Say **"sleep"**, **"hide"**,
  **"go away"** or **"that's all"** and Ma shrinks back to the mini orb.
  **"Show yourself"** / **"come back"** summons again. Only
  **"shutdown assistant"** (or "exit ma" / "exit jarvis") closes Ma fully;
  a bare "shutdown" asks whether you meant close or sleep. Right-click the
  orb for Open / Sleep / Voice on-off / Exit. **Ctrl+Alt+M** toggles
  summon/sleep while the app has focus (Tkinter cannot register a true
  system-wide hotkey without extra dependencies). Set `MA_START_AWAKE=1`
  in `.env` to start with the full HUD open instead of the mini orb.
- **Jarvis HUD** — dark glass window with a realistic arc-reactor orb that
  breathes when idle, ripples while listening, spins while thinking and
  pulses while speaking. Chat transcript, quick-action chips, drag by the
  header, always-on-top toggle.
- **Real actions, not theory** — say **"open youtube and play Paro
  song"**, **"play Paro song in youtube"**, **"youtube Paro"** or
  **"play songs"** and Ma opens youtube.com, searches, and plays the
  first song with autoplay in your **Brave** browser. The first video is
  resolved from YouTube's public search page, so **no yt-dlp install is
  required** (yt-dlp is only an optional backup). Compound commands and
  mishearings ("paro saong", "you tube") are understood, and YouTube is
  never treated as a missing app. **"Open youtube"** alone opens
  youtube.com in Brave. While a song plays: **"pause"**, **"resume"**,
  **"mute"**, **"unmute"**, **"next"**, **"previous"**, **"forward"**,
  **"back"**, **"fullscreen"**, **"close youtube"**, **"louder"** /
  **"softer"** / **"volume 40"** all work. **"Search google for …"** and
  **"open example.com"** open in Brave. **"Open WhatsApp"**,
  **"open Spotify"**, **"open VS Code"**, **"open Brave"** really launch
  the app — known install paths, Windows protocol apps and your Start
  Menu shortcuts are all searched, with fuzzy names ("watsapp" works).
  Sites open in Brave too: **"open github"**.
- **Stop mid-sentence, listening that does not die** — while Ma is
  reading a long paragraph, just say **"stop"** (or "stop stop",
  "stop talking", "quiet", "enough") and she stops immediately, then
  listens for your next command. **"Stop" during a song pauses it.**
  The microphone is reopened for every listen, recognition has a hard
  timeout, errors rebuild the recogniser with backoff, room calibration
  is capped so music cannot deafen Ma, and a **watchdog restarts the
  voice loop automatically** if it ever hangs — the HUD shows
  `Listening…` / `Listening restarted…` so you can see it working.
  Typing `stop`, pressing **Esc**, or pressing the mic button also stops
  her. Honest limitation: on speakers the mic hears Ma's own voice, so
  an echo guard ignores transcripts matching what she is saying — if she
  is literally saying the word "stop" in a paragraph, say **"Ma, stop"**.
  Headphones make stop detection near-perfect.
- **Voice** — a background listening loop runs continuously (one thread,
  never freezes the UI; while Ma speaks it listens only for "stop").
  Say **"hey ma"** or **"jarvis tell a joke"**; while awake every command
  works. Clear queued speech
  (best Windows voice auto-picked, sentence-chunked, interruptible —
  press the mic to barge in). Speech recognition defaults to **en-IN**
  with cached room calibration and typo-tolerant command matching, so
  "wether in hyderabad" still works.
- **Memory** — "remember that my favourite colour is blue" →
  "what is my favourite colour". Notes, todos, reminders and timers are
  saved in SQLite and survive restarts. Destructive actions ask first.
- **Brave tab control** — **"remove tab"** / **"close this tab"** closes
  the open tab, **"new tab"** / **"open tab"** opens one, and
  **"open new tab and search best laptops"** searches in a new tab.
  Also **"next tab"**, **"previous tab"**, **"reopen closed tab"**,
  **"refresh page"**, **"go back"** / **"go forward"** (browser history;
  during a song these still seek), **"zoom in/out/reset"**,
  **"copy link"**, **"bookmark this"**, **"find price on page"**,
  **"scroll down/up"**, **"top/bottom of page"**, **"private window"**,
  **"browser history"**, **"address bar"** and **"print page"**.
  Ma focuses your Brave window first and never sends tab keys to another
  app by mistake. **"Close all tabs"** and **"close Brave"** ask first.
- **Window & app control** — **"close WhatsApp"**, **"close Spotify"**
  (apps with possible unsaved work, like Word or VS Code, ask first),
  **"minimize Brave"**, **"maximize Spotify"**, **"switch to VS Code"**,
  **"show desktop"**, **"snap left/right"**, **"switch window"**,
  **"clipboard history"**, **"task view"**, **"emoji panel"** and
  **"dictation"**.
- **Typing & shortcuts** — **"type hello everyone"** types into the
  focused field (unicode included), **"press enter/escape/tab"**,
  **"select all"**, **"copy"**, **"paste"**, **"cut"**, **"undo"**,
  **"redo"** and **"save"**.
- **Folders & PC features** — **"open downloads folder"**,
  **"open documents/desktop/pictures"**, **"battery percentage"**,
  **"Wi-Fi status"** (turning Wi-Fi on/off honestly needs administrator
  rights; **"open Wi-Fi settings"** opens the right page),
  **"brightness up/down"**, **"brightness 70"**, **"dark mode on/off"**,
  **"light mode"**, **"empty recycle bin"** (asks first),
  **"take note …"** and **"read my notes"**.
- **Skills** — time/date, weather (no API key), safe calculator, unit
  conversion, real app/site opening and YouTube playback in Brave
  (argv-only launching, no shell injection), media/volume control,
  screenshot, system info, jokes, quotes, "repeat that",
  "what song is playing", and confirmed PC actions: "lock my pc",
  "shutdown pc in 10 minutes", "cancel shutdown" (Ma always asks first).
- **Light on your laptop** — tuned for ASUS VivoBook X1605VA
  (i7-13620H, 16 GB RAM, Intel UHD, no GPU): CPU-only, no CUDA, no
  PyTorch, nothing heavy to download. One install:
  `pip install -r requirements-windows.txt` on Python 3.11. Optional
  packages missing? Ma falls back gracefully and says what is missing.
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
python -m ma --voice-test        # hear Ma + PASS/FAIL per speech backend
python -m ma --doctor            # check mic, speech, TTS, Gemini key
```

## No voice? Fix it in one minute

Ma speaks through a fallback chain — **Windows SAPI → pyttsx3 →
PowerShell speech** (built into Windows, no installs needed) — with a
fresh voice/engine for every reply and a watchdog that retries on the
next backend if one hangs or goes silent, so Ma keeps talking reply
after reply instead of only speaking the first one. The HUD
status line always shows which one is live, e.g. `Voice: on (SAPI)` or
`Voice: OFF — ...` with the reason. If you cannot hear Ma:

```powershell
pip install -r requirements-windows.txt
python -m ma --voice-test
```

You should hear *"Hello Nayeem, I am Ma. Voice test successful."* and see
PASS for the backend that spoke. Still silent? `python -m ma --doctor`
checks the microphone, speech recognition, every TTS backend and the
Gemini key, and Windows Settings → System → Sound controls the output
device and volume.

## Setup (.env)

Copy `.env.example` to `.env`. Everything is optional:

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Free key from https://aistudio.google.com/apikey — unlocks AI chat |
| `MA_USER_NAME` | Your name, for greetings |
| `MA_CITY` | Default city for "weather" |
| `MA_STT_LANGUAGE` | Speech recognition language (default `en-IN`) |
| `MA_TTS_RATE` / `MA_TTS_VOICE` | Speech speed / preferred voice name |
| `MA_BROWSER` | Browser for YouTube/sites: `brave` (default), `chrome`, `edge`, `default` |

## Commands to try

`Ma` / `Jarvis` (summon) · `jarvis tell a joke` · `sleep` · `hide` ·
`that's all` · `show yourself` · `shutdown assistant` ·
`help` · `weather in Hyderabad` · `calculate 15 percent of 2400` ·
`convert 5 km to miles` · `remember that my exam is on Monday` ·
`add todo finish assignment` · `remind me in 10 minutes to drink water` ·
`remind me at 5 pm to call mom` · `open youtube and play Paro song` · `play songs` · `pause` · `mute` ·
`next` · `close youtube` · `open whatsapp` · `open spotify` ·
`search google for best laptops` · `stop` (while Ma is talking) ·
`louder` · `volume 40` · `lock my pc` · `system info` ·
`tell me a joke` · `who is Alan Turing` · `remove tab` · `new tab` ·
`open new tab and search best laptops` · `next tab` ·
`reopen closed tab` · `refresh page` · `zoom in` · `copy link` ·
`bookmark this` · `find price on page` · `scroll down` ·
`close whatsapp` · `minimize brave` · `switch to vs code` ·
`show desktop` · `snap left` · `type hello everyone` ·
`press enter` · `select all` · `copy` · `paste` · `undo` · `save` ·
`open downloads folder` · `battery percentage` · `wifi status` ·
`brightness up` · `dark mode on` · `empty recycle bin` ·
`take note buy milk` · `read my notes`

## Project layout

```
ma_galaxy.py        thin launcher (backward compatible)
ma/
  brain.py          intent router + fuzzy command correction + confirmations
  memory.py         SQLite facts / notes / todos / reminders / history
  actions.py        real actions: YouTube playback in Brave, app launching
  desktop.py        Brave tabs, windows/apps, typing, folders, PC features
  skills.py         media, volume, system info, jokes (re-exports actions)
  knowledge.py      Gemini -> DuckDuckGo -> Wikipedia -> honest offline
  calc.py           safe AST calculator + unit conversion
  voice.py          TTS fallback chain (pyttsx3/SAPI/PowerShell) + STT
  hud.py            mini orb + summonable arc-reactor HUD (~60 fps)
  presence.py       summon/sleep state machine (wake names, debounce)
  cli.py            --text / --voice / --hud / --voice-test / --doctor
tests/test_ma.py    headless tests (no Windows/mic/network needed)
```

## Tests

```powershell
pip install pytest
pytest -q
```
