"""Desktop control: Brave tabs, windows/apps, typing and PC features.

Focus safety: browser shortcuts such as Ctrl+W are only sent after a
matching Brave/Chrome/Edge window has been found and activated. Adapters
are injectable for headless tests. No shell is used.
"""
from __future__ import annotations

import difflib
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from . import actions

KeyItem = tuple[str, ...] | tuple[str, str] | tuple[str, float]

BROWSER_TITLES = {
    "brave": ("brave",),
    "chrome": ("google chrome", "chrome"),
    "edge": ("microsoft edge", "edge"),
    "default": ("brave", "google chrome", "chrome", "microsoft edge",
                "edge", "mozilla firefox", "firefox"),
}

BROWSER_KEYS: dict[str, tuple[tuple[KeyItem, ...], str]] = {
    "close_tab": ((("ctrl", "w"),), "Closed the tab."),
    "new_tab": ((("ctrl", "t"),), "Opened a new tab."),
    "next_tab": ((("ctrl", "tab"),), "Switched to the next tab."),
    "previous_tab": ((("ctrl", "shift", "tab"),),
                     "Switched to the previous tab."),
    "reopen_tab": ((("ctrl", "shift", "t"),), "Reopened the closed tab."),
    "close_all_tabs": ((("ctrl", "shift", "w"),),
                       "Closed the browser window and its tabs."),
    "refresh": ((("ctrl", "r"),), "Reloaded the page."),
    "back": ((("alt", "left"),), "Went back."),
    "forward": ((("alt", "right"),), "Went forward."),
    "zoom_in": ((("ctrl", "+"),), "Zoomed in."),
    "zoom_out": ((("ctrl", "-"),), "Zoomed out."),
    "zoom_reset": ((("ctrl", "0"),), "Zoom reset to 100 percent."),
    "fullscreen": ((("f11",),), "Toggled fullscreen."),
    "copy_link": ((("ctrl", "l"), ("sleep", 0.15), ("ctrl", "c"),
                   ("escape",)), "Copied the page link."),
    "bookmark": ((("ctrl", "d"), ("sleep", 0.35), ("enter",)),
                 "Bookmarked this page."),
    "scroll_down": ((("pagedown",),), "Scrolled down."),
    "scroll_up": ((("pageup",),), "Scrolled up."),
    "page_top": ((("home",),), "Went to the top of the page."),
    "page_bottom": ((("end",),), "Went to the bottom of the page."),
    "new_window": ((("ctrl", "n"),), "Opened a new browser window."),
    "private_window": ((("ctrl", "shift", "n"),),
                       "Opened a private browser window."),
    "history": ((("ctrl", "h"),), "Opened browser history."),
    "browser_downloads": ((("ctrl", "j"),), "Opened browser downloads."),
    "address_bar": ((("ctrl", "l"),), "Address bar selected."),
    "print_page": ((("ctrl", "p"),), "Opened the print dialog."),
}

EDIT_SHORTCUTS: dict[str, tuple[tuple[str, ...], str]] = {
    "select_all": (("ctrl", "a"), "Selected everything."),
    "copy": (("ctrl", "c"), "Copied."),
    "paste": (("ctrl", "v"), "Pasted."),
    "cut": (("ctrl", "x"), "Cut."),
    "undo": (("ctrl", "z"), "Undid the last action."),
    "redo": (("ctrl", "y"), "Redid the action."),
    "save": (("ctrl", "s"), "Saved."),
}

PRESS_KEYS = {
    "enter": "enter", "return": "enter", "escape": "escape",
    "esc": "escape", "tab": "tab", "space": "space",
    "spacebar": "space", "backspace": "backspace", "delete": "delete",
    "del": "delete", "home": "home", "end": "end", "page up": "pageup",
    "page down": "pagedown", "up": "up", "down": "down", "left": "left",
    "right": "right", "up arrow": "up", "down arrow": "down",
    "left arrow": "left", "right arrow": "right",
}

UNSAVED_RISK_APPS = {
    "notepad", "word", "excel", "powerpoint", "vs code", "paint", "cmd",
    "powershell", "terminal", "brave", "chrome", "edge",
}
PROCESS_NAMES = {
    "brave": "brave.exe", "chrome": "chrome.exe", "edge": "msedge.exe",
    "vs code": "Code.exe", "spotify": "Spotify.exe",
    "whatsapp": "WhatsApp.exe", "telegram": "Telegram.exe",
    "discord": "Discord.exe", "notepad": "notepad.exe",
    "calculator": "CalculatorApp.exe", "file explorer": "explorer.exe",
    "task manager": "Taskmgr.exe", "paint": "mspaint.exe",
    "word": "WINWORD.EXE", "excel": "EXCEL.EXE",
    "powerpoint": "POWERPNT.EXE", "vlc": "vlc.exe", "cmd": "cmd.exe",
    "powershell": "powershell.exe", "terminal": "WindowsTerminal.exe",
    "snipping tool": "SnippingTool.exe",
}
FOLDER_NAMES = {
    "downloads": "Downloads", "download": "Downloads",
    "documents": "Documents", "document": "Documents", "docs": "Documents",
    "desktop": "Desktop", "pictures": "Pictures", "picture": "Pictures",
    "photos folder": "Pictures", "music": "Music", "videos": "Videos",
    "home": "", "home folder": "", "user folder": "",
}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _send_one_key(keys: tuple[str, ...]) -> bool:
    try:
        import pyautogui
        if len(keys) == 1:
            pyautogui.press(keys[0])
        else:
            pyautogui.hotkey(*keys)
        return True
    except Exception:
        return False


def _clipboard_set(text: str) -> bool:
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        return False


def type_text(text: str, typer=None, clipboard_setter=None,
              key_sender=None) -> str:
    """Type into the focused field; unicode via clipboard + Ctrl+V."""
    text = (text or "").strip()
    if not text:
        return "Tell me what to type, like: type hello everyone."
    send = key_sender or _send_one_key
    set_clipboard = clipboard_setter or _clipboard_set
    if any(ord(char) > 127 for char in text):
        if set_clipboard(text) and send(("ctrl", "v")):
            return f"Typed: {text}"
        return ("I could not type that text. Install the Windows extras "
                "with: pip install -r requirements-windows.txt")
    if typer is not None:
        try:
            typer(text)
            return f"Typed: {text}"
        except Exception:
            pass
    else:
        try:
            import pyautogui
            pyautogui.write(text, interval=0.01)
            return f"Typed: {text}"
        except Exception:
            pass
    if set_clipboard(text) and send(("ctrl", "v")):
        return f"Typed: {text}"
    return ("Typing needs the optional pyautogui package "
            "(pip install -r requirements-windows.txt).")


def send_sequence(sequence: tuple[KeyItem, ...], key_sender=None,
                  typer=None, clipboard_setter=None, sleeper=None) -> bool:
    send = key_sender or _send_one_key
    sleep = sleeper or time.sleep
    for item in sequence:
        if not item:
            continue
        if item[0] == "sleep":
            sleep(float(item[1]))
        elif item[0] == "type":
            result = type_text(str(item[1]), typer=typer,
                               clipboard_setter=clipboard_setter,
                               key_sender=send)
            if result.startswith(("I could not", "Typing needs")):
                return False
        elif not send(tuple(str(key) for key in item)):
            return False
    return True


def get_windows() -> list:
    try:
        import pygetwindow as gw
        return [w for w in gw.getAllWindows() if getattr(w, "title", "")]
    except Exception:
        return []


def _window_title(window) -> str:
    return str(getattr(window, "title", "") or "")


def _activate(window) -> bool:
    try:
        if getattr(window, "isMinimized", False):
            window.restore()
    except Exception:
        pass
    try:
        window.activate()
        return True
    except Exception:
        return False


def find_window(query: str, windows: list | None = None):
    """Find a window by app name/title fragment, fuzzy when needed."""
    windows = get_windows() if windows is None else windows
    if not windows:
        return None
    key = _norm(query)
    aliases = {key}
    matched = actions.match_app(query)
    if matched:
        canonical, spec = matched
        aliases.add(_norm(canonical))
        aliases.add(_norm(spec.display))
        aliases.update(_norm(alias) for alias in spec.aliases)
    aliases.discard("")
    scored: list[tuple[int, int, object]] = []
    for index, window in enumerate(windows):
        title = _norm(_window_title(window))
        if not title:
            continue
        score = 0
        for alias in aliases:
            if title == alias:
                score = max(score, 100)
            elif re.search(rf"(?:^| ){re.escape(alias)}(?: |$)", title):
                score = max(score, 90)
            elif alias in title:
                score = max(score, 75)
            elif title in alias and len(title) >= 4:
                score = max(score, 60)
        if score:
            scored.append((score, -index, window))
    if scored:
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return scored[0][2]
    titles = {_norm(_window_title(w)): w for w in windows
              if _norm(_window_title(w))}
    close = difflib.get_close_matches(key, list(titles), n=1, cutoff=0.72)
    return titles[close[0]] if close else None


def find_browser_window(browser: str | None = "brave",
                        windows: list | None = None):
    key = actions.normalize_browser(browser)
    windows = get_windows() if windows is None else windows
    hints = BROWSER_TITLES.get(key, BROWSER_TITLES["brave"])
    for hint in hints:
        for window in windows:
            title = _norm(_window_title(window))
            if re.search(rf"(?:^| ){re.escape(_norm(hint))}(?: |$)", title):
                return window
    return None


def focus_browser(browser: str | None = "brave", windows: list | None = None,
                  focuser=None) -> bool:
    """Activate the browser window. False means: do not send tab keys."""
    if focuser is not None:
        try:
            return bool(focuser())
        except Exception:
            return False
    window = find_browser_window(browser, windows=windows)
    return _activate(window) if window is not None else False


def _browser_label(browser: str | None) -> str:
    return actions.BROWSER_NAMES[actions.normalize_browser(browser)]


def browser_action(action: str, browser: str | None = "brave",
                   key_sender=None, windows: list | None = None,
                   focuser=None, sleeper=None) -> str:
    """Brave tab/page shortcut, only after Brave is focused."""
    action = (action or "").lower().strip()
    if action not in BROWSER_KEYS:
        return ("I can close, open, switch and reopen tabs, refresh, "
                "zoom, scroll and bookmark pages.")
    if not focus_browser(browser, windows=windows, focuser=focuser):
        label = _browser_label(browser)
        return (f"I could not find a {label} window, so I did not send "
                f"any tab keys. Say open {label.lower()} first.")
    sequence, confirmation = BROWSER_KEYS[action]
    if not send_sequence(sequence, key_sender=key_sender, sleeper=sleeper):
        return ("Browser control needs the optional pyautogui package "
                "(pip install -r requirements-windows.txt).")
    return confirmation


def find_on_page(query: str, browser: str | None = "brave", key_sender=None,
                 windows: list | None = None, focuser=None, typer=None,
                 clipboard_setter=None, sleeper=None) -> str:
    query = (query or "").strip()
    if not query:
        return "Tell me what to find, like: find price on page."
    if not focus_browser(browser, windows=windows, focuser=focuser):
        label = _browser_label(browser)
        return (f"I could not find a {label} window. "
                f"Say open {label.lower()} first.")
    sequence: tuple[KeyItem, ...] = (
        ("ctrl", "f"), ("sleep", 0.2), ("type", query), ("enter",))
    if not send_sequence(sequence, key_sender=key_sender, typer=typer,
                         clipboard_setter=clipboard_setter, sleeper=sleeper):
        return ("Find on page needs the optional pyautogui package "
                "(pip install -r requirements-windows.txt).")
    return f"Finding '{query}' on this page."


def new_tab_search(query: str, browser: str | None = "brave",
                   key_sender=None, windows: list | None = None,
                   focuser=None, typer=None, clipboard_setter=None,
                   sleeper=None, opener=None) -> str:
    """New Brave tab + search; direct search URL when no window is open."""
    query = (query or "").strip()
    if not query:
        return browser_action("new_tab", browser=browser,
                              key_sender=key_sender, windows=windows,
                              focuser=focuser, sleeper=sleeper)
    if focus_browser(browser, windows=windows, focuser=focuser):
        sequence: tuple[KeyItem, ...] = (
            ("ctrl", "t"), ("sleep", 0.25), ("type", query), ("enter",))
        if send_sequence(sequence, key_sender=key_sender, typer=typer,
                         clipboard_setter=clipboard_setter, sleeper=sleeper):
            return (f"Searching for {query} in a new "
                    f"{_browser_label(browser)} tab.")
    url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
    open_fn = opener or actions.open_url
    result = open_fn(url, browser=browser)
    if isinstance(result, actions.ActionResult):
        if not result.ok:
            return result.text
        return f"Searching for {query} in {result.browser}."
    return str(result)


def _call_window_method(window, method: str) -> bool:
    fn = getattr(window, method, None)
    if not callable(fn):
        return False
    try:
        fn()
        return True
    except Exception:
        return False


def window_action(action: str, app: str = "", windows: list | None = None,
                  key_sender=None, browser: str | None = "brave") -> str:
    """Minimise/maximise/restore/switch/snap windows and desktop keys."""
    action = (action or "").lower().strip()
    app = (app or "").strip()
    send = key_sender or _send_one_key
    if action == "show_desktop":
        return "Showing the desktop." if send(("win", "d")) else \
            "Desktop control needs the optional pyautogui package."
    if action in ("snap_left", "snap_right"):
        if app:
            window = find_window(app, windows=windows)
            if window is None or not _activate(window):
                return f"I could not find an open {app} window to snap."
        side = "left" if action == "snap_left" else "right"
        return f"Snapped the window to the {side}." if send(("win", side)) \
            else "Window control needs the optional pyautogui package."
    if action == "switch_window":
        return "Switched window." if send(("alt", "tab")) else \
            "Window control needs the optional pyautogui package."
    if action in ("clipboard_history", "task_view", "emoji_panel",
                  "dictation"):
        keys = {"clipboard_history": ("win", "v"),
                "task_view": ("win", "tab"),
                "emoji_panel": ("win", "."),
                "dictation": ("win", "h")}[action]
        labels = {"clipboard_history": "Opened clipboard history.",
                  "task_view": "Opened Task View.",
                  "emoji_panel": "Opened the emoji panel.",
                  "dictation": "Dictation is listening."}
        return labels[action] if send(keys) else \
            "That shortcut needs the optional pyautogui package."

    if _norm(app) in ("", "window", "this window", "browser", "brave",
                      "chrome", "edge"):
        browser_key = _norm(app) if _norm(app) in BROWSER_TITLES else browser
        window = find_browser_window(browser_key, windows=windows)
        label = _browser_label(browser_key)
    else:
        window = find_window(app, windows=windows)
        matched = actions.match_app(app)
        label = matched[1].display if matched else app.strip().title()
    if window is None:
        return f"I could not find an open {label} window."
    if action == "switch":
        return f"Switched to {label}." if _activate(window) else \
            f"I found {label}, but Windows would not bring it forward."
    if action == "minimize":
        if _call_window_method(window, "minimize"):
            return f"Minimized {label}."
        if _activate(window) and send(("win", "down")):
            return f"Minimized {label}."
        return f"I found {label}, but could not minimize it."
    if action == "maximize":
        _activate(window)
        if _call_window_method(window, "maximize"):
            return f"Maximized {label}."
        if send(("win", "up")):
            return f"Maximized {label}."
        return f"I found {label}, but could not maximize it."
    if action == "restore":
        if _call_window_method(window, "restore") and _activate(window):
            return f"Restored {label}."
        return f"I found {label}, but could not restore it."
    return "I can switch to, minimize, maximize, restore or snap windows."


def app_process_name(name: str) -> str:
    matched = actions.match_app(name)
    if matched:
        canonical, spec = matched
        if canonical in PROCESS_NAMES:
            return PROCESS_NAMES[canonical]
        for exe in spec.exe_names:
            if exe.lower().endswith(".exe"):
                return exe
    cleaned = re.sub(r"[^a-z0-9]+", "", _norm(name))
    return f"{cleaned}.exe" if cleaned else ""


def process_running(image_name: str, runner=None,
                    platform: str | None = None) -> bool:
    if not image_name:
        return False
    try:
        import psutil
        wanted = image_name.lower()
        return any((proc.info.get("name") or "").lower() == wanted
                   for proc in psutil.process_iter(["name"]))
    except Exception:
        pass
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return False
    run = runner or subprocess.run
    try:
        result = run(["tasklist.exe", "/FI", f"IMAGENAME eq {image_name}",
                      "/FO", "CSV", "/NH"], shell=False,
                     capture_output=True, text=True, timeout=5)
        return image_name.lower() in (result.stdout or "").lower()
    except Exception:
        return False


def close_app(name: str, windows: list | None = None, runner=None,
              process_checker=None, platform: str | None = None) -> str:
    """Close the app window first; taskkill only a confirmed process."""
    matched = actions.match_app(name)
    label = matched[1].display if matched else name.strip().title()
    window = find_window(name, windows=windows)
    if window is not None and _call_window_method(window, "close"):
        return f"Closed {label}."
    platform = sys.platform if platform is None else platform
    image = app_process_name(name)
    checker = process_checker or process_running
    if platform == "win32" and image and checker(image):
        run = runner or (lambda argv: subprocess.Popen(argv, shell=False))
        try:
            run(["taskkill.exe", "/IM", image])
            return f"Closed {label}."
        except (OSError, FileNotFoundError):
            return f"I found {label} running, but Windows would not close it."
    if window is not None:
        return f"I found {label}, but Windows would not close its window."
    return f"{label} does not seem to be open."


def needs_close_confirmation(name: str) -> bool:
    matched = actions.match_app(name)
    if not matched:
        return True
    return matched[0] in UNSAVED_RISK_APPS


def press_key(name: str, key_sender=None) -> str:
    key = PRESS_KEYS.get(_norm(name))
    if not key:
        return ("I can press enter, escape, tab, space, backspace, delete, "
                "home, end, page up, page down and the arrow keys.")
    send = key_sender or _send_one_key
    if not send((key,)):
        return ("Key presses need the optional pyautogui package "
                "(pip install -r requirements-windows.txt).")
    return f"Pressed {name.strip().lower()}."


def edit_shortcut(action: str, key_sender=None) -> str:
    action = (action or "").lower().strip()
    if action not in EDIT_SHORTCUTS:
        return "I can select all, copy, paste, cut, undo, redo and save."
    keys, confirmation = EDIT_SHORTCUTS[action]
    send = key_sender or _send_one_key
    if not send(keys):
        return ("Shortcuts need the optional pyautogui package "
                "(pip install -r requirements-windows.txt).")
    return confirmation


def open_folder(name: str, home: Path | None = None, opener=None,
                platform: str | None = None, exists=os.path.exists) -> str:
    key = re.sub(r"\s+folder$", "", _norm(name)).strip()
    platform = sys.platform if platform is None else platform
    if key in ("recycle bin", "trash"):
        if platform != "win32":
            return "The Recycle Bin is available on Windows."
        try:
            if opener is not None:
                opener("shell:RecycleBinFolder")
            else:
                subprocess.Popen(["explorer.exe", "shell:RecycleBinFolder"],
                                 shell=False)
            return "Opening Recycle Bin."
        except (OSError, FileNotFoundError):
            return "I could not open the Recycle Bin just now."
    if key not in FOLDER_NAMES:
        return ("I can open Downloads, Documents, Desktop, Pictures, "
                "Music, Videos, your home folder, or the Recycle Bin.")
    base = home or Path.home()
    folder = base / FOLDER_NAMES[key] if FOLDER_NAMES[key] else base
    if not exists(str(folder)):
        return f"I could not find the {folder.name or 'home'} folder at {folder}."
    try:
        if opener is not None:
            opener(str(folder))
        elif platform == "win32" and hasattr(os, "startfile"):
            os.startfile(str(folder))
        else:
            subprocess.Popen(["xdg-open", str(folder)], shell=False)
    except (OSError, FileNotFoundError):
        return f"I could not open {folder} just now."
    return f"Opening {FOLDER_NAMES[key] or 'Home'} folder."


def _run_capture(argv: list[str], runner=None, timeout: float = 10.0):
    run = runner or subprocess.run
    return run(argv, shell=False, capture_output=True, text=True,
               timeout=timeout)


def battery_status(provider=None) -> str:
    if provider is None:
        try:
            import psutil
            provider = psutil.sensors_battery
        except Exception:
            return ("Battery status needs the psutil package "
                    "(pip install -r requirements.txt).")
    try:
        battery = provider()
    except Exception:
        battery = None
    if battery is None:
        return ("I could not read a battery on this PC. "
                "It may be running on AC power only.")
    percent = round(float(battery.percent))
    state = "charging" if getattr(battery, "power_plugged", False) \
        else "on battery"
    return f"Battery is at {percent} percent and {state}."


def _is_admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def wifi_action(action: str, runner=None, is_admin=None,
                platform: str | None = None) -> str:
    action = (action or "").lower().strip()
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "Wi-Fi control is available on Windows."
    if action == "status":
        try:
            result = _run_capture(
                ["netsh" + ".exe", "wlan", "show", "interfaces"],
                runner=runner)
            output = result.stdout or ""
        except Exception:
            return "I could not read the Wi-Fi status just now."
        state = re.search(r"State\s*:\s*(.+)", output)
        if not state:
            return "Wi-Fi does not seem to be connected right now."
        parts = [f"Wi-Fi is {state.group(1).strip().lower()}"]
        fields = {}
        for line in output.splitlines():
            if ":" in line:
                name, value = line.split(":", 1)
                fields[name.strip().lower()] = value.strip()
        network = fields.get("ssid", "")
        if network:
            parts.append(f"connected to {network}")
        if fields.get("signal"):
            parts.append(f"signal {fields['signal']}")
        return ", ".join(parts) + "."
    if action in ("on", "off"):
        admin = _is_admin() if is_admin is None else bool(is_admin())
        if not admin:
            return ("Turning Wi-Fi on or off needs administrator rights, "
                    "so Windows will not let me do it from here. Say "
                    "'open wifi settings' and I will open the right page.")
        value = "enabled" if action == "on" else "disabled"
        try:
            result = _run_capture(
                ["netsh" + ".exe", "interface", "set", "interface",
                 'name="Wi-Fi"', f"admin={value}"], runner=runner)
            if getattr(result, "returncode", 0):
                return ("Windows refused to change Wi-Fi. "
                        "The adapter may have a different name.")
        except Exception:
            return "I could not change Wi-Fi just now."
        return f"Wi-Fi turned {action}."
    return ("I can check Wi-Fi status. "
            "Turning it on or off needs administrator rights.")


def brightness_action(action: str, level: int | None = None, delta: int = 10,
                      runner=None, platform: str | None = None) -> str:
    """Brightness up/down/set via Windows WMI (laptop panel)."""
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "Brightness control is available on Windows laptops."
    get_script = ("(Get-CimInstance -Namespace root/WMI "
                  "-ClassName WmiMonitorBrightness).CurrentBrightness")
    try:
        result = _run_capture(
            ["powershell" + ".exe", "-NoProfile", "-Command", get_script],
            runner=runner)
        current = int(re.search(r"\d+", result.stdout or "").group(0))
    except Exception:
        return ("I could not read the screen brightness. This display may "
                "not support Windows brightness control.")
    if action == "status":
        return f"Brightness is at {current} percent."
    if level is not None:
        target = max(0, min(100, int(level)))
    elif action == "up":
        target = max(0, min(100, current + abs(delta)))
    elif action == "down":
        target = max(0, min(100, current - abs(delta)))
    else:
        return (f"Brightness is at {current} percent. "
                "Say brightness up, down, or brightness 70.")
    set_script = (
        "$m = Get-CimInstance -Namespace root/WMI "
        "-ClassName WmiMonitorBrightnessMethods; "
        "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
        f"-Arguments @{{Timeout=1; Brightness={target}}}")
    try:
        result = _run_capture(
            ["powershell" + ".exe", "-NoProfile", "-Command", set_script],
            runner=runner)
        if getattr(result, "returncode", 0):
            raise OSError("WMI refused")
    except Exception:
        return "Windows would not change the brightness on this display."
    return f"Brightness set to {target} percent."


class _WindowsThemeRegistry:
    PATH = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

    def get(self, name: str) -> int | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.PATH) as key:
                return int(winreg.QueryValueEx(key, name)[0])
        except (OSError, ValueError):
            return None

    def set(self, name: str, value: int) -> None:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.PATH) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(value))
        try:
            import ctypes
            ctypes.windll.user32.SendMessageTimeoutW(
                0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 1000, None)
        except Exception:
            pass


def dark_mode_action(mode: str, registry=None,
                     platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "Dark mode control is available on Windows."
    registry = registry or _WindowsThemeRegistry()
    try:
        dark_now = registry.get("AppsUseLightTheme") == 0
        if mode == "status":
            return "Dark mode is on." if dark_now else "Light mode is on."
        want_dark = {"on": True, "off": False,
                     "toggle": not dark_now}.get(mode)
        if want_dark is None:
            return "Say dark mode on, dark mode off, or toggle dark mode."
        value = 0 if want_dark else 1
        registry.set("AppsUseLightTheme", value)
        registry.set("SystemUsesLightTheme", value)
    except Exception:
        return "Windows would not change the theme just now."
    return "Dark mode on." if want_dark else "Light mode on."


def open_wifi_settings(opener=None, platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "Wi-Fi settings are available on Windows."
    try:
        if opener is not None:
            opener("ms-settings:network-wifi")
        elif hasattr(os, "startfile"):
            os.startfile("ms-settings:network-wifi")
        else:
            return "I could not open Wi-Fi settings just now."
    except (OSError, FileNotFoundError):
        return "I could not open Wi-Fi settings just now."
    return "Opening Wi-Fi settings."


def close_current_window(key_sender=None) -> str:
    send = key_sender or _send_one_key
    if not send(("alt", "f4")):
        return ("Window control needs the optional pyautogui package "
                "(pip install -r requirements-windows.txt).")
    return "Closed the current window."


def empty_recycle_bin(runner=None, platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return "The Recycle Bin is available on Windows."
    if runner is not None:
        try:
            result = runner()
            return "Recycle Bin emptied." if result in (0, True, None) else \
                "The Recycle Bin could not be emptied. It may already be empty."
        except Exception:
            return "The Recycle Bin could not be emptied just now."
    try:
        import ctypes
        result = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
        if result == 0:
            return "Recycle Bin emptied."
        return "The Recycle Bin could not be emptied. It may already be empty."
    except Exception:
        return "The Recycle Bin could not be emptied just now."




