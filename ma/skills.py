"""Skills: safe system actions. Everything optional/lazy; nothing shell-injectable."""
from __future__ import annotations

import os
import platform
import random
import re
import subprocess
import sys
import urllib.parse
import webbrowser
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
}

# Allowlisted desktop apps per OS. Values are argv lists — never a shell string.
APPS: dict[str, dict[str, list[str]]] = {
    "win32": {"notepad": ["notepad.exe"], "calculator": ["calc.exe"],
              "calc": ["calc.exe"], "paint": ["mspaint.exe"],
              "explorer": ["explorer.exe"], "files": ["explorer.exe"],
              "cmd": ["cmd.exe"], "terminal": ["wt.exe"],
              "vs code": ["code"], "vscode": ["code"], "code": ["code"],
              "chrome": ["chrome"], "edge": ["msedge"],
              "settings": ["cmd", "/c", "start", "ms-settings:"]},
    "linux": {"calculator": ["gnome-calculator"], "files": ["xdg-open", str(Path.home())],
              "vs code": ["code"], "vscode": ["code"], "code": ["code"],
              "terminal": ["gnome-terminal"]},
    "darwin": {"calculator": ["open", "-a", "Calculator"],
               "files": ["open", str(Path.home())],
               "vs code": ["code"], "code": ["code"]},
}

JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I told my computer I needed a break. Now it will not stop sending me KitKat ads.",
    "Why did the developer go broke? He used up all his cache.",
    "There are only 10 types of people: those who understand binary and those who do not.",
    "Why do Java developers wear glasses? Because they do not C sharp.",
    "My Wi-Fi went down for five minutes today. I had to talk to my family. They seem nice.",
]
QUOTES = [
    "The best way to predict the future is to invent it. — Alan Kay",
    "Simplicity is the soul of efficiency. — Austin Freeman",
    "Whether you think you can or you think you cannot, you are right. — Henry Ford",
    "It always seems impossible until it is done. — Nelson Mandela",
    "Discipline equals freedom. — Jocko Willink",
    "Stay hungry, stay foolish. — Steve Jobs",
]


def valid_url(url: str) -> str | None:
    """Return a safe https URL or None. Blocks shell metachars and odd schemes."""
    url = url.strip()
    if any(c in url for c in ' \t\n\r"\'`$;&|<>\\'):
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


def open_site(target: str) -> str:
    key = target.strip().lower()
    url = SITES.get(key) or valid_url(target)
    if not url:
        return (f"I do not have '{target}' in my safe site list. "
                "Try a known site like YouTube or GitHub, or give me a full web address.")
    webbrowser.open(url)
    return f"Opening {key if key in SITES else url}."


def open_app(name: str) -> str:
    key = name.strip().lower()
    argv = APPS.get(sys.platform, {}).get(key)
    if not argv:
        known = ", ".join(sorted(APPS.get(sys.platform, {}))) or "none on this system"
        return f"I cannot open '{name}' safely. Apps I know here: {known}."
    try:
        subprocess.Popen(argv, shell=False,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, FileNotFoundError):
        return f"I tried, but {key} does not seem to be installed."
    return f"Opening {key}."


def youtube_search(query: str, music: bool = False) -> str:
    q = urllib.parse.quote_plus(query)
    url = (f"https://music.youtube.com/search?q={q}" if music
           else f"https://www.youtube.com/results?search_query={q}")
    webbrowser.open(url)
    return f"{'Playing search' if music else 'Searching YouTube'} for {query}."


def web_search(query: str) -> str:
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
    return f"Searching the web for {query}."


def system_info() -> str:
    lines = [f"System: {platform.system()} {platform.release()}",
             f"Machine: {platform.machine()}",
             f"Python: {platform.python_version()}"]
    try:
        import psutil  # optional
        vm = psutil.virtual_memory()
        lines.append(f"CPU: {psutil.cpu_percent(interval=0.2):.0f}% used")
        lines.append(f"RAM: {vm.percent:.0f}% used "
                     f"({vm.used / 1e9:.1f} of {vm.total / 1e9:.1f} GB)")
        battery = psutil.sensors_battery()
        if battery:
            lines.append(f"Battery: {battery.percent:.0f}%"
                         f"{' (charging)' if battery.power_plugged else ''}")
        disk = psutil.disk_usage(str(Path.home()))
        lines.append(f"Disk: {disk.percent:.0f}% used, {disk.free / 1e9:.0f} GB free")
    except ImportError:
        lines.append("(Install psutil for live CPU, RAM and battery numbers.)")
    return "\n".join(lines)


def _media_key(key: str) -> bool:
    try:
        import pyautogui  # optional, Windows-friendly
        pyautogui.press(key)
        return True
    except Exception:
        return False


def media_control(action: str) -> str:
    keys = {"play": "playpause", "pause": "playpause", "resume": "playpause",
            "next": "nexttrack", "previous": "prevtrack", "prev": "prevtrack",
            "stop": "stop"}
    key = keys.get(action)
    if not key:
        return "I can play, pause, or skip to the next or previous track."
    if _media_key(key):
        return {"playpause": "Play/pause sent.", "nexttrack": "Next track.",
                "prevtrack": "Previous track.", "stop": "Stopped."}[key]
    return ("Media keys need the optional pyautogui package "
            "(pip install -r requirements-voice.txt).")


def set_volume(level: int | None = None, delta: int | None = None,
               mute: bool = False) -> str:
    if sys.platform != "win32":
        return "Volume control is available on Windows with the optional pycaw package."
    try:
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = cast(interface, POINTER(IAudioEndpointVolume))
        if mute:
            volume.SetMute(1, None)
            return "Muted."
        current = round(volume.GetMasterVolumeLevelScalar() * 100)
        target = level if level is not None else current + (delta or 0)
        target = max(0, min(100, target))
        volume.SetMasterVolumeLevelScalar(target / 100, None)
        volume.SetMute(0, None)
        return f"Volume set to {target}%."
    except Exception:
        return ("Volume control needs the optional Windows packages "
                "(pip install -r requirements-windows.txt).")


def screenshot() -> str:
    folder = Path.home() / "Pictures"
    folder.mkdir(parents=True, exist_ok=True)
    from datetime import datetime
    path = folder / f"ma-screenshot-{datetime.now():%Y%m%d-%H%M%S}.png"
    try:
        import pyautogui
        pyautogui.screenshot(str(path))
        return f"Screenshot saved to {path}."
    except Exception:
        return ("Screenshots need the optional pyautogui package "
                "(pip install -r requirements-voice.txt).")


def joke() -> str:
    return random.choice(JOKES)


def quote() -> str:
    return random.choice(QUOTES)


def os_name() -> str:
    return os.name
