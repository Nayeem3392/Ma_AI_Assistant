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
import ntpath
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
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
# YouTube: resolve the actual first video, then play it (autoplay).
# --------------------------------------------------------------------------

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


def resolve_youtube(query: str, extractor=None) -> tuple[str, str] | None:
    """(watch_url_with_autoplay, title) for the first result, or None."""
    entry = (extractor or _ytdlp_extract)(query)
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


def play_youtube(query: str, browser: str | None = "brave", resolver=None,
                 **kw) -> str:
    """Play the first matching video in Brave; honest search fallback."""
    query = " ".join((query or "").split()).strip(" .!")
    if not query:
        return "Tell me what to play — like: play Paro song."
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
    return (f"I could not fetch the exact video, so I opened YouTube "
            f"search for {query} in {result.browser}. "
            "Tap the first result to play it. "
            "(Install yt-dlp for direct playback: "
            "pip install -r requirements-windows.txt)")


def youtube_search(query: str, browser: str | None = "brave", **kw) -> str:
    url = ("https://www.youtube.com/results?search_query="
           + urllib.parse.quote_plus(query))
    result = open_url(url, browser=browser, **kw)
    if not result.ok:
        return result.text
    return f"Searching YouTube for {query} in {result.browser}."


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
