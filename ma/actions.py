"""Real actions: play the actual YouTube video in Brave, open real apps.

Everything here is injectable for headless tests (fake popen / startfile /
exists / which / resolver) and never uses a shell: subprocess argv lists
only, URLs validated, app targets from a known map or the Windows Start
Menu. Confirmations are honest — Ma only says "Playing" when a watch URL
was actually resolved and launched, and says so when it fell back to a
search page or the default browser.
"""
from __future__ import annotations

import difflib
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "github": "https://github.com", "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com", "instagram": "https://www.instagram.com",
    "twitter": "https://x.com", "x": "https://x.com",
    "facebook": "https://www.facebook.com", "whatsapp": "https://web.whatsapp.com",
    "spotify": "https://open.spotify.com", "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in", "flipkart": "https://www.flipkart.com",
    "wikipedia": "https://en.wikipedia.org", "maps": "https://maps.google.com",
    "stackoverflow": "https://stackoverflow.com", "linkedin": "https://www.linkedin.com",
    "brave search": "https://search.brave.com",
}

BROWSER_NAMES = {"brave": "Brave", "chrome": "Chrome", "edge": "Edge",
                 "default": "your default browser"}


def valid_url(url: str) -> str | None:
    """Return a safe https URL or None. Blocks shell metachars and odd schemes."""
    url = url.strip()
    if any(c in url for c in ' \t\n\r"\'`$;|<>\\'):
        return None
    if not url.startswith(("http://", "https://")):
        if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(/[a-z0-9\-._~!$&'()*+,;=:@%/?#]*)?",
                        url, re.IGNORECASE):
            url = "https://" + url
        else:
            return None
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return url


def normalize_browser(preference: str | None) -> str:
    pref = (preference or "brave").strip().lower()
    return pref if pref in BROWSER_NAMES else "brave"


def _env_path(env: dict, key: str, *parts: str) -> str | None:
    base = env.get(key)
    if not base:
        return None
    # Windows paths must join with backslashes even when tests run on Linux.
    if "\\" in base or re.match(r"^[A-Za-z]:", base):
        return ntpath.join(base, *parts)
    return str(Path(base, *parts))


def browser_candidates(name: str, env: dict | None = None,
                       platform: str | None = None) -> list[str]:
    """Executable candidates for a browser, best first."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        rel = {
            "brave": ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            "chrome": ("Google", "Chrome", "Application", "chrome.exe"),
            "edge": ("Microsoft", "Edge", "Application", "msedge.exe"),
        }.get(name)
        if not rel:
            return []
        roots = ["ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"]
        return [p for p in (_env_path(env, r, *rel) for r in roots) if p]
    return {"brave": ["brave-browser", "brave"],
            "chrome": ["google-chrome", "chromium", "chromium-browser"],
            "edge": ["microsoft-edge"]}.get(name, [])


def find_browser(preference: str | None = "brave", env: dict | None = None,
                 platform: str | None = None, exists=os.path.exists,
                 which=shutil.which) -> tuple[str, str | None]:
    """(browser_key, executable|None). None means: use the OS default."""
    pref = normalize_browser(preference)
    if pref == "default":
        return "default", None
    for candidate in browser_candidates(pref, env, platform):
        if os.path.isabs(candidate) or ntpath.isabs(candidate):
            if exists(candidate):
                return pref, candidate
        else:
            found = which(candidate)
            if found:
                return pref, found
    # PATH lookup by plain name as a last resort (portable installs).
    plain = {"brave": "brave", "chrome": "chrome", "edge": "msedge"}[pref]
    found = which(plain)
    return (pref, found) if found else (pref, None)


@dataclass
class ActionResult:
    text: str
    ok: bool = True
    url: str = ""
    browser: str = ""


def open_url(url: str, browser: str | None = "brave", popen=subprocess.Popen,
             browser_open=webbrowser.open, env: dict | None = None,
             platform: str | None = None, exists=os.path.exists,
             which=shutil.which) -> ActionResult:
    """Open a URL in the preferred browser (Brave by default)."""
    safe = valid_url(url)
    if not safe:
        return ActionResult(f"I cannot open '{url}' safely.", ok=False)
    key, exe = find_browser(browser, env, platform, exists, which)
    if exe:
        try:
            popen([exe, safe], shell=False, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL)
            return ActionResult("", url=safe, browser=BROWSER_NAMES[key])
        except (OSError, FileNotFoundError):
            pass  # fall through to default browser, said out loud by caller
    try:
        browser_open(safe)
    except Exception:
        return ActionResult("I could not open a browser just now.", ok=False, url=safe)
    label = "your default browser"
    if key != "default":
        label = f"your default browser ({BROWSER_NAMES[key]} was not found)"
    return ActionResult("", url=safe, browser=label)


def open_site(target: str, browser: str | None = "brave", **kw) -> str:
    key = target.strip().lower()
    url = SITES.get(key) or valid_url(target)
    if not url:
        return (f"I do not have '{target}' in my safe site list. "
                "Try a known site like YouTube or GitHub, or give me a full web address.")
    result = open_url(url, browser=browser, **kw)
    if not result.ok:
        return result.text
    name = key.title() if key in SITES else url
    return f"Opening {name} in {result.browser}."


def web_search(query: str, browser: str | None = "brave", **kw) -> str:
    url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
    result = open_url(url, browser=browser, **kw)
    if not result.ok:
        return result.text
    return f"Searching the web for {query} in {result.browser}."


# --------------------------------------------------------------------------
# YouTube: parse every natural variant, resolve the actual first video
# from the public search page (no yt-dlp install required), play in Brave.
# --------------------------------------------------------------------------

_YOUTUBE_WORD = r"(?:youtube|you\s*tube|youtub|you\s*toob|utube)"
_FILLER_TAIL = re.compile(
    r"(?:\s+(?:please|song|songs|saong|saongs|video|videos|music|track|"
    r"official\s+video|full\s+song))+$", re.IGNORECASE)


def normalize_command_text(text: str) -> str:
    """Normalise common speech-recognition slips without mangling names."""
    text = " ".join((text or "").strip().strip(" .!?,").split())
    text = re.sub(r"\byou\s*tube\b|\byoutub\b|\byou\s*toob\b|\butube\b",
                  "youtube", text, flags=re.IGNORECASE)
    text = re.sub(r"\bsaongs?\b|\bsongg\b|\bsogn\b", "song", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\bplaye\b|\bpaly\b", "play", text, flags=re.IGNORECASE)
    text = re.sub(r"\bopn\b|\bopem\b", "open", text, flags=re.IGNORECASE)
    return text


def clean_song_query(query: str) -> str:
    """Strip command filler: 'paro song please' -> 'paro'."""
    query = normalize_command_text(query)
    query = re.sub(r"^(?:the|a|an)\s+", "", query, flags=re.IGNORECASE)
    query = re.sub(r"\s+(?:in|on)\s+(?:youtube|brave(?:\s+browser)?)$", "",
                   query, flags=re.IGNORECASE)
    previous = None
    while previous != query:
        previous = query
        query = _FILLER_TAIL.sub("", query).strip(" .!?,")
    if query.lower() in ("", "song", "songs", "music", "a song", "some",
                         "any", "some music", "any song", "any songs"):
        return "trending songs"
    return query


def parse_youtube_command(text: str) -> tuple[str, str] | None:
    """Parse YouTube commands. Returns (kind, query) or None.

    kind: "play" (first video), "search" (results page), "open" (home).
    Handles compound commands first — "open youtube and play paro song"
    must NEVER fall through to app lookup ("didn't find youtube") or to
    a theory/knowledge answer.
    """
    text = normalize_command_text(text)
    text = re.sub(r"^(?:please\s+|can you\s+|could you\s+|will you\s+|"
                  r"i want to\s+|i wanna\s+)", "", text, flags=re.IGNORECASE)
    low = text.lower()
    if re.fullmatch(r"(?:open|go to|launch|start)\s+youtube"
                    r"(?:\s+in\s+brave(?:\s+browser)?)?", low):
        return "open", ""
    if low == "youtube":
        return "open", ""
    patterns = [
        # open youtube and play/search X ; open youtube play X
        (r"(?:open|go to)\s+youtube\s+(?:and\s+)?"
         r"(?:play|watch|listen to|search(?:\s+for)?)\s+(.+)$", "play"),
        (r"(?:open|go to)\s+youtube\s+(?:and\s+)?(.+)$", "play"),
        # search X on youtube / search youtube for X
        (r"search\s+youtube\s+(?:for\s+)?(.+)$", "search"),
        (r"search\s+(?:for\s+)?(.+?)\s+(?:in|on)\s+youtube$", "search"),
        # youtube play X / youtube X
        (r"youtube\s+(?:play|watch|listen to|search(?:\s+for)?)\s+(.+)$", "play"),
        (r"youtube\s+(.+)$", "play"),
        # open/play/watch/listen X in/on youtube
        (r"(?:open|play|watch|listen to|put on)\s+(.+?)\s+"
         r"(?:in|on)\s+youtube(?:\s+in\s+brave(?:\s+browser)?)?$", "play"),
        # play X / put on X / listen to X (music intent)
        (r"(?:play|put on|listen to)\s+(.+)$", "play"),
        # open X song/video/music
        (r"open\s+(.+\s(?:song|video|music))$", "play"),
    ]
    for pattern, kind in patterns:
        match = re.match(pattern, text, re.IGNORECASE)
        if not match:
            continue
        query = clean_song_query(match.group(1))
        # "open youtube and play" with nothing after it: just open YouTube.
        if query.lower() in ("play", "watch", "search", "listen"):
            return "open", ""
        return kind, query
    if re.fullmatch(r"(?:play|put on)\s+(?:songs?|music|a song|some music)",
                    low):
        return "play", "trending songs"
    return None


def _title_text(title_obj) -> str:
    if isinstance(title_obj, dict):
        runs = title_obj.get("runs") or []
        if runs:
            return "".join(str(r.get("text", "")) for r in runs).strip()
        return str(title_obj.get("simpleText") or "").strip()
    return str(title_obj or "").strip()


def _length_seconds(renderer: dict) -> int | None:
    text = _title_text(renderer.get("lengthText"))
    parts = text.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return None


def parse_first_youtube_video(html: str) -> tuple[str, str] | None:
    """First real video from a YouTube search-results page.

    Parses ytInitialData JSON and walks videoRenderer entries in order.
    Ad slots and Shorts shelves use different renderers, so they are
    naturally skipped; very short videos are deprioritised when a normal
    video exists further down. Returns (watch_url_autoplay, title).
    """
    if not html:
        return None
    candidates: list[tuple[int, str, str]] = []  # (priority, id, title)
    marker = "ytInitialData"
    idx = html.find(marker)
    data = None
    if idx >= 0:
        brace = html.find("{", idx)
        if brace >= 0:
            try:
                data, _ = json.JSONDecoder().raw_decode(html[brace:])
            except (ValueError, RecursionError):
                data = None
    if data is not None:
        stack = [data]
        seen = 0
        while stack and seen < 200000:
            node = stack.pop()
            seen += 1
            if isinstance(node, dict):
                renderer = node.get("videoRenderer")
                if isinstance(renderer, dict):
                    video_id = str(renderer.get("videoId") or "")
                    title = _title_text(renderer.get("title"))
                    if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
                        length = _length_seconds(renderer)
                        is_short = "#shorts" in title.lower() or (
                            length is not None and length <= 60)
                        candidates.append((1 if is_short else 0,
                                           video_id, title))
                # Preserve document order: push children reversed.
                stack.extend(reversed(list(node.values())))
            elif isinstance(node, list):
                stack.extend(reversed(node))
    if not candidates:
        # Fallback: raw videoId scan (still skips obvious shorts paths).
        for video_id in re.findall(r'"videoId":"([A-Za-z0-9_-]{6,20})"', html):
            candidates.append((0, video_id, ""))
            break
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[0])  # stable: keeps page order
    _prio, video_id, title = candidates[0]
    return (f"https://www.youtube.com/watch?v={video_id}&autoplay=1",
            (title or "YouTube video")[:90])


def fetch_youtube_search_html(query: str, timeout: float = 8.0,
                              opener=None) -> str | None:
    """Fetch the public YouTube search page with a browser user-agent."""
    url = ("https://www.youtube.com/results?search_query="
           + urllib.parse.quote_plus(query) + "&hl=en&gl=IN")
    request = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/124.0 Safari/537.36"),
        "Accept-Language": "en-IN,en;q=0.9",
        "Cookie": "CONSENT=YES+cb; SOCS=CAI",
    })
    try:
        open_fn = opener or urllib.request.urlopen
        with open_fn(request, timeout=timeout) as response:
            raw = response.read(2_500_000)
        return raw.decode("utf-8", "replace")
    except Exception:
        return None


def _ytdlp_extract(query: str) -> dict | None:
    """First YouTube result via yt-dlp (lazy import). None on any failure."""
    try:
        import yt_dlp
    except ImportError:
        return None
    options = {"quiet": True, "no_warnings": True, "noplaylist": True,
               "skip_download": True, "socket_timeout": 8,
               "extract_flat": "in_playlist"}
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query}", download=False)
    except Exception:
        return None
    entries = (info or {}).get("entries") or []
    return entries[0] if entries else None


def resolve_youtube(query: str, extractor=None, fetcher=None,
                    html_parser=None) -> tuple[str, str] | None:
    """(watch_url_with_autoplay, title) for the first result, or None.

    Default order: public search-page parse (no installs needed), then
    yt-dlp if present. An explicitly injected extractor (tests) wins.
    """
    if extractor is not None:
        entry = extractor(query)
        if not entry:
            return None
        video_id = entry.get("id")
        url = entry.get("webpage_url") or entry.get("url") or ""
        if video_id and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", str(video_id)):
            url = f"https://www.youtube.com/watch?v={video_id}"
        if not url.startswith("https://www.youtube.com/watch"):
            return None
        separator = "&" if "?" in url else "?"
        title = (entry.get("title") or query).strip()
        return f"{url}{separator}autoplay=1", title[:90]
    html = (fetcher or fetch_youtube_search_html)(query)
    if html:
        resolved = (html_parser or parse_first_youtube_video)(html)
        if resolved:
            return resolved
    entry = _ytdlp_extract(query)
    if entry:
        return resolve_youtube(query, extractor=lambda _q: entry)
    return None


def play_youtube(query: str, browser: str | None = "brave", resolver=None,
                 **kw) -> str:
    """Play the first matching video in Brave; honest search fallback."""
    query = clean_song_query(query)
    resolved = (resolver or resolve_youtube)(query)
    if resolved:
        url, title = resolved
        result = open_url(url, browser=browser, **kw)
        if not result.ok:
            return result.text
        return f"Playing {title} on YouTube in {result.browser}."
    url = "https://www.youtube.com/results?search_query=" + \
        urllib.parse.quote_plus(query)
    result = open_url(url, browser=browser, **kw)
    if not result.ok:
        return result.text
    return (f"I opened YouTube search for {query} in {result.browser}. "
            "The first result is at the top — say pause, mute or next "
            "while it plays.")


def youtube_search(query: str, browser: str | None = "brave", **kw) -> str:
    url = ("https://www.youtube.com/results?search_query="
           + urllib.parse.quote_plus(clean_song_query(query)))
    result = open_url(url, browser=browser, **kw)
    if not result.ok:
        return result.text
    return f"Searching YouTube for {clean_song_query(query)} in {result.browser}."


def open_youtube_home(browser: str | None = "brave", **kw) -> str:
    result = open_url("https://www.youtube.com", browser=browser, **kw)
    if not result.ok:
        return result.text
    return f"Opening YouTube in {result.browser}."


# --------------------------------------------------------------------------
# Media control while a song/video plays (YouTube keys + media keys).
# --------------------------------------------------------------------------

# action -> (pyautogui key/hotkey, spoken confirmation)
YOUTUBE_KEYS = {
    "pause": (("k",), "Paused."),
    "resume": (("k",), "Playing."),
    "play": (("k",), "Playing."),
    "mute": (("m",), "Muted."),
    "unmute": (("m",), "Unmuted."),
    "fullscreen": (("f",), "Fullscreen."),
    "seek_forward": (("l",), "Forward 10 seconds."),
    "seek_back": (("j",), "Back 10 seconds."),
    "next": (("shift", "n"), "Next video."),
    "previous": (("shift", "p"), "Previous video."),
    "close_tab": (("ctrl", "w"), "Closed the tab."),
    "volume_up": (("up",), "Volume up."),
    "volume_down": (("down",), "Volume down."),
}
_MEDIA_FALLBACK = {"pause": "playpause", "resume": "playpause",
                   "play": "playpause", "next": "nexttrack",
                   "previous": "prevtrack", "stop": "stop",
                   "mute": "volumemute", "unmute": "volumemute",
                   "volume_up": "volumeup", "volume_down": "volumedown"}


def _focus_browser_window(title_hint: str = "YouTube") -> bool:
    """Bring the Brave/YouTube window forward so keys land on the video."""
    try:
        import pygetwindow as gw
    except Exception:
        return False
    try:
        windows = [w for w in gw.getAllWindows()
                   if w.title and (title_hint.lower() in w.title.lower()
                                   or "brave" in w.title.lower())]
        if not windows:
            return False
        window = windows[0]
        try:
            if window.isMinimized:
                window.restore()
        except Exception:
            pass
        window.activate()
        return True
    except Exception:
        return False


def _send_keys(keys: tuple[str, ...]) -> bool:
    try:
        import pyautogui
        if len(keys) == 1:
            pyautogui.press(keys[0])
        else:
            pyautogui.hotkey(*keys)
        return True
    except Exception:
        return False


def media_action(action: str, key_sender=None, focuser=None,
                 platform: str | None = None) -> str:
    """Pause/mute/next/seek/etc. Focuses Brave/YouTube first when possible,
    sends the YouTube shortcut, and falls back to system media keys."""
    action = (action or "").lower().strip()
    send = key_sender or _send_keys
    focus = focuser or _focus_browser_window
    if action == "stop":
        action = "pause"
    if action in YOUTUBE_KEYS:
        keys, confirmation = YOUTUBE_KEYS[action]
        try:
            focus()
        except Exception:
            pass
        if send(keys):
            return confirmation
        fallback = _MEDIA_FALLBACK.get(action)
        if fallback and send((fallback,)):
            return confirmation
        return ("Media control needs the optional pyautogui package "
                "(pip install -r requirements-windows.txt).")
    return "I can pause, resume, mute, unmute, skip, seek, or go fullscreen."


def lock_pc(runner=None, platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "Locking the PC is available on Windows."
    run = runner or (lambda argv: subprocess.Popen(argv, shell=False))
    try:
        run(["rundll32.exe", "user32.dll,LockWorkStation"])
        return "Locking your PC."
    except (OSError, FileNotFoundError):
        return "I could not lock the PC just now."


def shutdown_pc(minutes: float = 0, runner=None,
                platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "PC shutdown scheduling is available on Windows."
    seconds = max(0, int(minutes * 60))
    run = runner or (lambda argv: subprocess.Popen(argv, shell=False))
    try:
        run(["shutdown.exe", "/s", "/t", str(seconds)])
    except (OSError, FileNotFoundError):
        return "I could not schedule the shutdown just now."
    if seconds == 0:
        return "Shutting down the PC now. Say cancel shutdown quickly to stop it."
    return (f"PC will shut down in {minutes:g} minutes. "
            "Say cancel shutdown to stop it.")


def cancel_shutdown(runner=None, platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "PC shutdown scheduling is available on Windows."
    run = runner or (lambda argv: subprocess.Popen(argv, shell=False))
    try:
        run(["shutdown.exe", "/a"])
        return "Shutdown cancelled."
    except (OSError, FileNotFoundError):
        return "There was no shutdown to cancel."


# --------------------------------------------------------------------------
# Apps: known map + protocol apps + Start Menu shortcuts + PATH lookup.
# --------------------------------------------------------------------------

@dataclass
class AppSpec:
    display: str
    aliases: tuple[str, ...] = ()
    exe_names: tuple[str, ...] = ()          # PATH / System32 names
    paths: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (env root, parts)
    protocol: str = ""                        # os.startfile target
    args: tuple[str, ...] = ()


def _p(root: str, *parts: str) -> tuple[str, tuple[str, ...]]:
    return (root, parts)


APP_SPECS: dict[str, AppSpec] = {
    "brave": AppSpec("Brave", ("brave browser",), ("brave",),
                     (_p("ProgramFiles", "BraveSoftware", "Brave-Browser",
                         "Application", "brave.exe"),
                      _p("LOCALAPPDATA", "BraveSoftware", "Brave-Browser",
                         "Application", "brave.exe"))),
    "chrome": AppSpec("Chrome", ("google chrome",), ("chrome",),
                      (_p("ProgramFiles", "Google", "Chrome", "Application",
                          "chrome.exe"),
                       _p("LOCALAPPDATA", "Google", "Chrome", "Application",
                          "chrome.exe"))),
    "edge": AppSpec("Edge", ("microsoft edge",), ("msedge",),
                    (_p("ProgramFiles(x86)", "Microsoft", "Edge",
                        "Application", "msedge.exe"),
                     _p("ProgramFiles", "Microsoft", "Edge", "Application",
                        "msedge.exe"))),
    "vs code": AppSpec("VS Code", ("vscode", "visual studio code", "code"),
                       ("code",),
                       (_p("LOCALAPPDATA", "Programs", "Microsoft VS Code",
                           "Code.exe"),)),
    "spotify": AppSpec("Spotify", (), ("spotify",),
                       (_p("APPDATA", "Spotify", "Spotify.exe"),),
                       protocol="spotify:"),
    "whatsapp": AppSpec("WhatsApp", ("whats app",), ("whatsapp",),
                        (_p("LOCALAPPDATA", "WhatsApp", "WhatsApp.exe"),),
                        protocol="whatsapp:"),
    "telegram": AppSpec("Telegram", (), ("telegram",),
                        (_p("APPDATA", "Telegram Desktop", "Telegram.exe"),),
                        protocol="tg:"),
    "discord": AppSpec("Discord", (), ("discord",),
                       (_p("LOCALAPPDATA", "Discord", "Update.exe"),),
                       args=("--processStart", "Discord.exe")),
    "notepad": AppSpec("Notepad", (), ("notepad.exe", "notepad")),
    "calculator": AppSpec("Calculator", ("calc",), ("calc.exe", "calc")),
    "file explorer": AppSpec("File Explorer", ("explorer", "files", "file manager"),
                             ("explorer.exe", "explorer")),
    "settings": AppSpec("Settings", ("windows settings",), (),
                        protocol="ms-settings:"),
    "task manager": AppSpec("Task Manager", ("taskmgr",), ("taskmgr.exe",)),
    "paint": AppSpec("Paint", ("ms paint",), ("mspaint.exe",)),
    "word": AppSpec("Word", ("microsoft word", "winword"), ("winword.exe",),
                    (_p("ProgramFiles", "Microsoft Office", "root", "Office16",
                        "WINWORD.EXE"),)),
    "excel": AppSpec("Excel", ("microsoft excel",), ("excel.exe",),
                     (_p("ProgramFiles", "Microsoft Office", "root", "Office16",
                         "EXCEL.EXE"),)),
    "powerpoint": AppSpec("PowerPoint", ("microsoft powerpoint", "ppt"),
                          ("powerpnt.exe",),
                          (_p("ProgramFiles", "Microsoft Office", "root",
                              "Office16", "POWERPNT.EXE"),)),
    "vlc": AppSpec("VLC", ("vlc player",), ("vlc",),
                   (_p("ProgramFiles", "VideoLAN", "VLC", "vlc.exe"),)),
    "cmd": AppSpec("Command Prompt", ("command prompt",), ("cmd.exe",)),
    "powershell": AppSpec("PowerShell", ("windows powershell",),
                          ("powershell.exe", "pwsh")),
    "terminal": AppSpec("Terminal", ("windows terminal",), ("wt.exe", "wt")),
    "camera": AppSpec("Camera", (), (), protocol="microsoft.windows.camera:"),
    "photos": AppSpec("Photos", ("gallery",), (), protocol="ms-photos:"),
    "store": AppSpec("Microsoft Store", ("microsoft store", "windows store"),
                     (), protocol="ms-windows-store:"),
    "clock": AppSpec("Clock", ("alarms", "alarm"), (), protocol="ms-clock:"),
    "snipping tool": AppSpec("Snipping Tool", ("snip",), ("SnippingTool.exe",),
                             protocol="ms-screenclip:"),
}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def match_app(name: str) -> tuple[str, AppSpec] | None:
    """Exact alias first, then fuzzy. Returns (canonical, spec)."""
    key = _norm(name)
    key = re.sub(r"\s+(app|application|browser)$", "", key).strip() or key
    for canonical, spec in APP_SPECS.items():
        if key == canonical or key in spec.aliases:
            return canonical, spec
    names: dict[str, str] = {}
    for canonical, spec in APP_SPECS.items():
        names[canonical] = canonical
        for alias in spec.aliases:
            names[alias] = canonical
    close = difflib.get_close_matches(key, list(names), n=1, cutoff=0.72)
    if close:
        canonical = names[close[0]]
        return canonical, APP_SPECS[canonical]
    # Substring: "open my whatsapp please" style leftovers.
    for alias, canonical in sorted(names.items(), key=lambda kv: -len(kv[0])):
        if alias and alias in key:
            return canonical, APP_SPECS[canonical]
    return None


def suggest_app(name: str) -> str:
    close = difflib.get_close_matches(_norm(name), list(APP_SPECS), n=1,
                                      cutoff=0.45)
    return close[0] if close else ""


def start_menu_shortcuts(env: dict | None = None) -> list[Path]:
    env = os.environ if env is None else env
    roots = []
    for key in ("APPDATA", "ProgramData"):
        base = env.get(key)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows" /
                         "Start Menu" / "Programs")
    found: list[Path] = []
    for root in roots:
        try:
            found.extend(root.rglob("*.lnk"))
        except OSError:
            continue
    return found


def find_start_menu(name: str, shortcuts: list[Path] | None = None,
                    env: dict | None = None) -> Path | None:
    """Fuzzy-match an app name against Start Menu shortcut names."""
    shortcuts = start_menu_shortcuts(env) if shortcuts is None else shortcuts
    if not shortcuts:
        return None
    key = _norm(name)
    by_stem = {_norm(ntpath.splitext(ntpath.basename(str(p)))[0]): p
               for p in shortcuts}
    if key in by_stem:
        return by_stem[key]
    close = difflib.get_close_matches(key, list(by_stem), n=1, cutoff=0.72)
    if close:
        return by_stem[close[0]]
    for stem, path in by_stem.items():
        if key and (key in stem or stem in key):
            return path
    return None


@dataclass
class LaunchPlan:
    display: str
    kind: str            # argv | startfile
    target: object       # list[str] for argv, str for startfile


def plan_app_launch(name: str, env: dict | None = None,
                    platform: str | None = None, exists=os.path.exists,
                    which=shutil.which,
                    shortcuts: list[Path] | None = None) -> LaunchPlan | None:
    """Decide HOW to launch an app, without launching. None = not found."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    matched = match_app(name)
    if platform != "win32":
        # Keep the old cross-platform behaviour for the common few.
        simple = {"calculator": ["gnome-calculator"],
                  "vs code": ["code"], "terminal": ["gnome-terminal"],
                  "file explorer": ["xdg-open", str(Path.home())]}
        if matched and matched[0] in simple and which(simple[matched[0]][0]):
            return LaunchPlan(matched[1].display, "argv", simple[matched[0]])
        if matched:
            for exe in matched[1].exe_names:
                found = which(exe)
                if found:
                    return LaunchPlan(matched[1].display, "argv",
                                      [found, *matched[1].args])
        return None
    if matched:
        _canonical, spec = matched
        for root, parts in spec.paths:
            candidate = _env_path(env, root, *parts)
            if candidate and exists(candidate):
                return LaunchPlan(spec.display, "argv",
                                  [candidate, *spec.args])
        for exe in spec.exe_names:
            found = which(exe)
            if found:
                return LaunchPlan(spec.display, "argv", [found, *spec.args])
            # System32 tools (notepad/calc/explorer...) launch by bare
            # name on Windows even when PATH lookup in this process fails.
            if exe.endswith(".exe"):
                return LaunchPlan(spec.display, "argv", [exe, *spec.args])
        if spec.protocol:
            return LaunchPlan(spec.display, "startfile", spec.protocol)
    shortcut = find_start_menu(name, shortcuts=shortcuts, env=env)
    if shortcut is not None:
        display = ntpath.splitext(ntpath.basename(str(shortcut)))[0]
        return LaunchPlan(display, "startfile", str(shortcut))
    found = which(_norm(name).replace(" ", ""))
    if found:
        return LaunchPlan(name.strip().title(), "argv", [found])
    return None


def open_app(name: str, env: dict | None = None, platform: str | None = None,
             exists=os.path.exists, which=shutil.which,
             shortcuts: list[Path] | None = None, popen=subprocess.Popen,
             startfile=None) -> str:
    """Really open the app; confirm only after the launch attempt."""
    plan = plan_app_launch(name, env=env, platform=platform, exists=exists,
                           which=which, shortcuts=shortcuts)
    if plan is None:
        suggestion = suggest_app(name)
        hint = f" Did you mean {suggestion}?" if suggestion else ""
        known = "Brave, WhatsApp, Spotify, VS Code, Telegram, Discord, " \
                "Notepad, Calculator, File Explorer, Settings"
        return (f"I could not find an app called '{name}' on this PC.{hint} "
                f"Apps I can open include: {known}, plus anything in your "
                "Start Menu.")
    try:
        if plan.kind == "startfile":
            opener = startfile or getattr(os, "startfile", None)
            if opener is None:
                return f"I found {plan.display}, but this system cannot launch it."
            opener(plan.target)
        else:
            popen(plan.target, shell=False, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL)
    except (OSError, FileNotFoundError):
        return (f"I tried to open {plan.display}, but it does not seem to "
                "be installed or Windows refused to start it.")
    return f"Opening {plan.display}."
