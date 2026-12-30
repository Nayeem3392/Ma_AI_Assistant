"""Summon/sleep presence: call "Ma" or "Jarvis" and the HUD comes to you.

Headless and testable. The HUD/CLI feed every heard/typed phrase through a
PresenceController:

- asleep (mini orb / hidden): only wake phrases act, everything else is
  ignored so background talk never triggers commands.
- awake (HUD on screen): every command works; sleep phrases hide the HUD
  back to the mini orb; explicit exit phrases close the assistant fully.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

NAMES = r"(?:ma|jarvis)"

# Wake: "ma", "jarvis", "hey ma", "hello jarvis", "wake up ma",
# "ma come here", "hey jarvis tell a joke" (remainder = command).
_WAKE = re.compile(
    r"^(?:(?:hey|hello|hi|ok|okay)\s+)?" + NAMES + r"\b[\s,!.:-]*"
    r"(?:come here|come back|wake up)?[\s,!.:-]*",
    re.IGNORECASE)
_WAKE_UP = re.compile(
    r"^wake up(?:\s+" + NAMES + r")?\b[\s,!.:-]*", re.IGNORECASE)
_BARE_NAME = re.compile(r"^" + NAMES + r"[\s,!.:-]*$", re.IGNORECASE)

SLEEP_PHRASES = {
    "sleep", "go to sleep", "go sleep", "hide", "hide yourself", "go away",
    "dismiss", "dismissed", "that's all", "thats all", "that is all",
    "good night", "bye", "goodbye", "close yourself", "minimize",
    "minimise", "stand by", "standby",
}
SHOW_PHRASES = {
    "show yourself", "come back", "show up", "appear", "come here",
    "open yourself", "summon", "i need you",
}
EXIT_PHRASES = {
    "shutdown assistant", "shut down assistant", "exit ma", "exit jarvis",
    "quit ma", "quit jarvis", "close assistant", "shutdown ma",
    "shutdown jarvis", "shut down ma", "shut down jarvis",
    "exit assistant", "quit assistant", "power off", "turn yourself off",
}
# Ambiguous: could mean hide or close — the brain asks to confirm.
AMBIGUOUS_EXIT = {"shutdown", "shut down", "exit", "quit", "close"}


def _clean(text: str) -> str:
    return " ".join((text or "").strip().lower().strip(" .!?,").split())


def strip_wake(text: str) -> tuple[str, bool]:
    """Remove a leading wake phrase. Returns (remainder, woke).

    "jarvis tell a joke" -> ("tell a joke", True)
    "hey ma" -> ("", True)   "ma" -> ("", True)
    "wake up jarvis, weather" -> ("weather", True)
    "what time is it" -> ("what time is it", False)
    """
    raw = (text or "").strip()
    if _BARE_NAME.match(raw):
        return "", True
    match = _WAKE_UP.match(raw)
    if match and match.end() > 0:
        # Only treat bare "wake up" as a wake if a name follows or it is
        # the whole phrase; "wake up at 6" is a reminder-style sentence.
        rest = raw[match.end():].strip()
        if NAMES and re.search(NAMES, raw[:match.end()], re.IGNORECASE):
            return rest, True
        if not rest:
            return "", True
    match = _WAKE.match(raw)
    if match:
        # Guard: a sentence merely starting with a name-like word that is
        # not addressing the assistant, e.g. "market news" — \b in the
        # pattern already prevents that. "ma" alone handled above.
        return raw[match.end():].strip(), True
    return raw, False


def classify(text: str) -> tuple[str, str]:
    """Classify a phrase: (kind, remainder).

    kind is one of: wake, sleep, show, exit, ambiguous_exit, command.
    remainder is the command to run ("" for pure presence phrases).
    """
    cleaned = _clean(text)
    if not cleaned:
        return "command", ""
    # Explicit exit wins even while asleep, and even with a wake prefix
    # ("jarvis shutdown assistant").
    remainder, woke = strip_wake(text)
    inner = _clean(remainder)
    if cleaned in EXIT_PHRASES or inner in EXIT_PHRASES:
        return "exit", ""
    # Trailing address: "go to sleep jarvis", "sleep ma".
    cleaned = re.sub(r"\s+" + NAMES + r"$", "", cleaned)
    inner = re.sub(r"\s+" + NAMES + r"$", "", inner)
    if cleaned in AMBIGUOUS_EXIT or inner in AMBIGUOUS_EXIT:
        return "ambiguous_exit", ""
    if cleaned in SLEEP_PHRASES or inner in SLEEP_PHRASES:
        return "sleep", ""
    if cleaned in SHOW_PHRASES or inner in SHOW_PHRASES:
        return "show", ""
    if woke:
        return "wake", remainder.strip()
    return "command", (text or "").strip()


@dataclass
class Decision:
    action: str          # summon | hide | exit | ignore | command | confirm_exit
    command: str = ""    # command text to run, if any
    awake: bool = False  # presence state after this decision


class PresenceController:
    """Asleep/awake state machine with wake debounce. Thread-safe enough
    for a single voice loop + UI events (all transitions are idempotent)."""

    def __init__(self, awake: bool = False, debounce_seconds: float = 1.5):
        self.awake = awake
        self.debounce_seconds = debounce_seconds
        self._last_wake_at = 0.0

    def feed(self, text: str, source: str = "voice",
             now: float | None = None) -> Decision:
        """Feed a heard/typed phrase. Text typed into the HUD counts as
        already-awake interaction, so it always runs."""
        now = time.monotonic() if now is None else now
        kind, remainder = classify(text)

        if kind == "exit":
            self.awake = False
            return Decision("exit", awake=False)
        if kind == "ambiguous_exit":
            # Only meaningful while awake; asleep, ignore background talk.
            if self.awake or source == "text":
                return Decision("confirm_exit", awake=self.awake)
            return Decision("ignore", awake=False)
        if kind == "sleep":
            if self.awake or source == "text":
                self.awake = False
                return Decision("hide", awake=False)
            return Decision("ignore", awake=False)
        if kind in ("wake", "show"):
            already = self.awake
            self.awake = True
            # Debounce repeated wake shouts ("ma! ma! ma!") so the HUD
            # does not re-animate/greet three times.
            if already and not remainder and \
                    now - self._last_wake_at < self.debounce_seconds:
                return Decision("ignore", awake=True)
            if not remainder:
                self._last_wake_at = now
            return Decision("summon", command=remainder, awake=True)
        # Plain command.
        if self.awake or source == "text":
            self.awake = True
            return Decision("command", command=remainder, awake=True)
        return Decision("ignore", awake=False)

    def summon(self) -> Decision:
        """Click/hotkey summon."""
        self.awake = True
        self._last_wake_at = time.monotonic()
        return Decision("summon", awake=True)

    def sleep(self) -> Decision:
        self.awake = False
        return Decision("hide", awake=False)
