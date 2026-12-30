"""The brain: fast local intents first, then Gemini, then knowledge, then honesty."""
from __future__ import annotations

import difflib
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import actions, knowledge, skills
from .calc import CalcError, calculate, convert, format_number
from .config import Settings
from .memory import Memory
from .presence import classify, strip_wake  # noqa: F401  (re-exported)


# Command vocabulary for typo correction. Only these words get fuzzy-fixed,
# so names/places in a sentence are never mangled.
COMMAND_WORDS = ["weather", "remind", "reminder", "timer", "calculate", "convert",
                 "open", "play", "pause", "resume", "volume", "mute", "unmute",
                 "screenshot", "joke", "quote", "remember", "forget", "note",
                 "todo", "todos", "search", "time", "date", "help", "system",
                 "youtube", "google", "github", "notepad", "calculator",
                 "shutdown", "exit", "temperature", "morning", "notes", "show",
                 "list", "next", "previous", "stop", "sleep", "hide", "dismiss",
                 "jarvis", "wake", "brave", "whatsapp", "spotify",
                 "telegram", "discord", "quiet", "enough", "fullscreen",
                 "louder", "softer", "repeat", "lock"]
_SYNONYMS = [
    (r"^(?:please )?(?:launch|start|run) ", "open "),
    (r"^(?:please )?put on ", "play "),
    (r"^(?:please )?set (?:a )?reminder", "remind me"),
    (r"\bwhats\b", "what is"), (r"\bwhat's\b", "what is"),
    (r"\bgonna\b", "going to"), (r"\bwanna\b", "want to"),
    (r"\bpls\b", "please"), (r"\bplz\b", "please"),
    # "shut up" / "be quiet" mean stop talking, handled as stop commands.
    (r"\bto do\b", "todo"), (r"\bto-do\b", "todo"),
]


_NEVER_CORRECT = {"that", "this", "with", "from", "please", "thanks", "your",
                  "mine", "what", "when", "where", "tell", "give", "make",
                  "want", "need", "have", "will", "just", "some", "about"}


def correct_command(text: str) -> str:
    """Fix likely STT/typing slips in command words: 'wether'->weather,
    'rember'->remember, 'opn youtube'->open youtube. Conservative on purpose."""
    lowered = text.strip()
    for pattern, repl in _SYNONYMS:
        lowered = re.sub(pattern, repl, lowered, flags=re.IGNORECASE)
    words = lowered.split()
    fixed = []
    for i, word in enumerate(words):
        bare = word.strip(".,!?").lower()
        # Only correct the first three words (the command part) and long words.
        if i < 3 and len(bare) >= (3 if i == 0 else 4) and bare not in COMMAND_WORDS and bare not in _NEVER_CORRECT:
            match = difflib.get_close_matches(bare, COMMAND_WORDS, n=1, cutoff=0.75)
            if match:
                word = match[0]
        fixed.append(word)
    return " ".join(fixed)


@dataclass
class Reply:
    text: str
    intent: str = "chat"
    exit: bool = False
    # Presence action for the UI to consume: summon | hide | exit | ""
    action: str = ""


def parse_duration(text: str) -> float | None:
    """'10 minutes', '1 hour 30 minutes', '90 seconds' -> seconds."""
    total = 0.0
    found = False
    for amount, unit in re.findall(
            r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)",
            text.lower()):
        factor = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit[0]]
        total += float(amount) * factor
        found = True
    return total if found else None


def parse_clock(text: str, now: datetime | None = None) -> datetime | None:
    """'at 5 pm', 'at 17:30', 'at 5:30 am' -> next occurrence."""
    match = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", text.lower())
    if not match:
        return None
    hour, minute, ampm = int(match.group(1)), int(match.group(2) or 0), match.group(3)
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    now = now or datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


HELP = """Here is what I can do — just ask naturally:
• Time & date: "what time is it", "what is today's date"
• Weather: "weather in Hyderabad" (set MA_CITY in .env for plain "weather")
• Maths: "calculate 15 percent of 2400", "convert 5 km to miles"
• Memory: "remember that my favourite colour is blue", "what is my favourite colour"
• Notes & tasks: "note buy milk", "add todo finish assignment", "show my todos", "done 2"
• Reminders: "remind me in 10 minutes to drink water", "remind me at 5 pm to call mom"
• Timer: "set a timer for 5 minutes"
• Open apps for real: "open whatsapp", "open spotify", "open vs code",
  "open brave", "open file explorer" (plus anything in your Start Menu)
• Open sites in Brave: "open youtube", "open github.com"
• Play on YouTube in Brave: "open youtube and play Paro song",
  "play Paro song in youtube", "youtube Paro", "play songs" — Ma opens
  youtube.com, searches, and plays the first song
• Stop me mid-sentence: just say "stop" while I am talking
• While a song plays: "pause", "resume", "mute", "unmute", "next",
  "previous", "forward", "back", "fullscreen", "close youtube",
  "volume up", "louder", "volume 40"
• Search & sites: "search google for best laptops", "open example.com"
• PC: "take a screenshot", "lock my pc" (asks first),
  "shutdown pc in 10 minutes" (asks first), "cancel shutdown"
• System: "system info", "take a screenshot"
• Fun: "tell me a joke", "give me a quote"
• Knowledge: "who is Alan Turing", "what is photosynthesis", "search for best laptops"
Presence: call "Ma" or "Jarvis" and I come on screen ("hey jarvis",
"wake up ma", "ma come here"). Say "sleep", "hide" or "that's all" and I
shrink back to the mini orb. Say "shutdown assistant" to close me fully."""


class Assistant:
    def __init__(self, settings: Settings | None = None, memory: Memory | None = None):
        self.settings = settings or Settings.from_env()
        self.memory = memory or Memory(self.settings.db_path)
        self._scheduler_stop = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self.on_reminder = None  # callable(str) set by UI/CLI
        self.is_speaking = lambda: False  # set by UI/CLI (stop vs media)
        self._pending_confirm: str | None = None
        self._pending_shutdown_minutes: float = 0
        self.media_playing = False       # a YouTube song/video is playing
        self.media_paused = False
        self.last_youtube_title = ""
        self.last_reply_text = ""

    # -- scheduler -------------------------------------------------------
    def start_scheduler(self) -> None:
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        self._scheduler_stop.clear()

        def loop() -> None:
            while not self._scheduler_stop.wait(1.0):
                for reminder in self.memory.due_reminders():
                    message = f"Reminder: {reminder.text}"
                    if self.on_reminder:
                        try:
                            self.on_reminder(message)
                        except Exception:
                            pass

        self._scheduler_thread = threading.Thread(
            target=loop, name="ma-scheduler", daemon=True)
        self._scheduler_thread.start()

    def stop_scheduler(self) -> None:
        self._scheduler_stop.set()

    # -- main entry --------------------------------------------------------
    def handle(self, raw: str) -> Reply:
        kind, remainder = classify(raw or "")
        if kind == "wake" and not remainder:
            name = self.settings.user_name
            return Reply(f"Yes{', ' + name if name else ''}? I am listening.",
                         "wake", action="summon")
        if kind in ("sleep", "show", "exit", "ambiguous_exit") \
                and not self._pending_confirm:
            if kind == "sleep":
                reply = Reply("Going to sleep. Call Ma or Jarvis when you need me.",
                              "sleep", action="hide")
            elif kind == "show":
                name = self.settings.user_name
                reply = Reply(f"Here{', ' + name if name else ''}. I am listening.",
                              "wake", action="summon")
            elif kind == "exit":
                reply = Reply("Shutting down. Goodbye.", "exit",
                              exit=True, action="exit")
            else:
                self._pending_confirm = "exit_assistant"
                reply = Reply("Close me fully, or just sleep? Say yes to close, "
                              "or say sleep to hide me.", "confirm")
            self.memory.log("user", (raw or "").strip())
            self.memory.log("assistant", reply.text)
            return reply
        text = remainder if kind == "wake" else (raw or "").strip()
        self.memory.log("user", text)
        if self._pending_confirm:
            answer = text.lower().strip(" .!")
            pending, self._pending_confirm = self._pending_confirm, None
            if pending == "exit_assistant" and answer in (
                    "sleep", "hide", "just sleep", "go to sleep"):
                reply = Reply("Going to sleep. Call Ma or Jarvis when you need me.",
                              "sleep", action="hide")
            elif answer in ("yes", "yeah", "yep", "confirm", "do it", "sure", "ok", "okay"):
                if pending == "exit_assistant":
                    reply = Reply("Shutting down. Goodbye.", "exit",
                                  exit=True, action="exit")
                elif pending == "clear_memory":
                    self.memory.clear_all()
                    reply = Reply("Done. Memory, notes, tasks and reminders cleared.",
                                  "confirm")
                elif pending == "lock_pc":
                    reply = Reply(actions.lock_pc(), "lock_pc")
                elif pending == "shutdown_pc":
                    reply = Reply(actions.shutdown_pc(
                        self._pending_shutdown_minutes), "shutdown_pc")
                else:
                    reply = Reply("Done.", "confirm")
            else:
                reply = Reply("Cancelled. Nothing was changed.", "confirm")
            self.memory.log("assistant", reply.text)
            return reply
        text = correct_command(text)
        reply = self._route(text.lower().strip(" .!"), text)
        if reply.intent != "repeat":
            self.last_reply_text = reply.text
        self.memory.log("assistant", reply.text)
        return reply

    def _route(self, t: str, original: str) -> Reply:  # noqa: C901 - router
        s = self.settings
        if t in ("forget everything", "clear memory", "delete everything",
                 "erase memory", "clear all data", "delete all"):
            self._pending_confirm = "clear_memory"
            return Reply("That will erase my memory, notes, tasks and reminders. "
                         "Say yes to confirm, or anything else to cancel.", "confirm")
        # exit — exact phrases only (the old substring bug closed on "close youtube")
        if t in ("shutdown assistant", "exit ma", "exit jarvis"):
            return Reply("Shutting down. Goodbye.", "exit", exit=True, action="exit")
        if t in ("help", "what can you do", "commands", "menu"):
            return Reply(HELP, "help")
        if re.fullmatch(r"(hi|hello|hey|yo|good morning|good afternoon|good evening)( ma| jarvis)?", t):
            hour = datetime.now().hour
            greet = ("Good morning" if hour < 12 else
                     "Good afternoon" if hour < 17 else "Good evening")
            who = f", {s.user_name}" if s.user_name else ""
            return Reply(f"{greet}{who}. How can I help?", "greeting")
        if "your name" in t or t in ("who are you", "introduce yourself"):
            return Reply(f"I am {s.name}, your personal AI assistant. "
                         "I remember things, run your tasks, and answer questions.", "identity")
        if "how are you" in t:
            return Reply("Running smooth and ready. How are you?", "chat")

        # ---- REAL ACTIONS FIRST: open/play/stop beat theory answers ----
        action_reply = self._actions(t, original)
        if action_reply is not None:
            return action_reply

        # memory
        m = re.match(r"remember (?:that )?(?:my )?(.+?) (?:is|are) (.+)$", t)
        if m:
            self.memory.remember(m.group(1), m.group(2))
            return Reply(f"Saved. Your {m.group(1)} is {m.group(2)}.", "remember")
        m = re.match(r"remember (?:that )?(.+)$", t)
        if m and not re.search(r"\bin \d|\bat \d", t):
            self.memory.remember(m.group(1)[:60], m.group(1))
            return Reply("Saved to memory.", "remember")
        m = re.match(r"(?:what is|what's|tell me) my (.+?)\??$", t)
        if m:
            value = self.memory.recall(m.group(1))
            if value:
                return Reply(f"Your {m.group(1)} is {value}.", "recall")
            hits = self.memory.search_facts(m.group(1))
            if hits:
                return Reply("; ".join(f"{k}: {v}" for k, v in hits), "recall")
            return Reply(f"I do not know your {m.group(1)} yet. "
                         f"Tell me: remember my {m.group(1)} is ...", "recall")
        m = re.match(r"forget (?:my )?(.+)$", t)
        if m:
            ok = self.memory.forget(m.group(1))
            return Reply("Forgotten." if ok else "I had nothing saved for that.", "forget")
        if t in ("what do you remember", "show memory", "my facts"):
            facts = self.memory.all_facts()
            return Reply("\n".join(f"• {k}: {v}" for k, v in facts)
                         or "My memory is empty so far.", "recall")

        # reminders & timers
        if t.startswith(("remind me", "set a reminder", "reminder")) or "timer" in t:
            return self._reminder(t, original)

        # notes & todos
        m = re.match(r"(?:note|take a note|write down)[:\s]+(.+)$", original, re.IGNORECASE)
        if m:
            self.memory.add_note(m.group(1).strip())
            return Reply("Note saved.", "note")
        if t in ("show notes", "my notes", "list notes", "show my notes"):
            notes = self.memory.notes()
            return Reply("\n".join(f"• {n}" for n in notes) or "No notes yet.", "note")
        m = re.match(r"(?:add )?(?:todo|task)[:\s]+(.+)$", original, re.IGNORECASE)
        if m and not t.startswith(("show", "list", "my")):
            todo_id = self.memory.add_todo(m.group(1).strip())
            return Reply(f"Task {todo_id} added: {m.group(1).strip()}", "todo")
        if t in ("show todos", "my todos", "list todos", "show tasks", "my tasks",
                 "show my todos", "show my tasks", "list my todos"):
            todos = self.memory.todos()
            return Reply("\n".join(f"{i}. {text}" for i, text, _ in todos)
                         or "No open tasks. Clean slate.", "todo")
        m = re.match(r"(?:done|complete|finish)(?: task| todo)? (\d+)$", t)
        if m:
            ok = self.memory.complete_todo(int(m.group(1)))
            return Reply("Marked done. Nice work." if ok
                         else "I could not find that open task.", "todo")

        # time & date
        now = datetime.now()
        if re.search(r"\b(time|clock)\b", t) and "timer" not in t:
            return Reply(f"It is {now:%I:%M %p}.", "time")
        if re.search(r"\b(date|day today|today's date)\b", t) or t == "what day is it":
            return Reply(f"Today is {now:%A, %d %B %Y}.", "date")

        # calculator & conversion
        m = re.match(r"(?:calculate|calc|compute|what is|what's|solve)\s+(.+)$", t)
        if m and re.search(r"\d", m.group(1)) and \
                re.search(r"plus|minus|times|divided|percent|[\+\-\*/\^×÷]", m.group(1)):
            try:
                return Reply(f"{m.group(1)} = {format_number(calculate(m.group(1)))}",
                             "calculate")
            except CalcError as exc:
                return Reply(str(exc), "calculate")
        m = re.match(r"(?:convert\s+)?(\d+(?:\.\d+)?)\s*([a-z]+)\s+(?:to|in)\s+([a-z]+)$", t)
        if m:
            try:
                result = convert(float(m.group(1)), m.group(2), m.group(3))
                return Reply(f"{m.group(1)} {m.group(2)} = {format_number(result)} "
                             f"{m.group(3)}", "convert")
            except CalcError as exc:
                return Reply(str(exc), "convert")

        # weather
        if "weather" in t or "temperature outside" in t:
            m = re.search(r"(?:weather|temperature)(?: in| at| for)? ([a-z .'-]+)$", t)
            city = (m.group(1).strip() if m and m.group(1).strip() not in ("", "today")
                    else s.city)
            if not city:
                return Reply("Which city? Ask like: weather in Hyderabad. "
                             "You can also set MA_CITY in the .env file.", "weather")
            if not s.allow_network:
                return Reply("Weather needs internet, and I am in offline mode.", "weather")
            result = knowledge.weather(city)
            return Reply(result or f"I could not fetch weather for {city} right now.",
                         "weather")

        # system / fun
        if t in ("system info", "system status", "pc info", "computer info", "status"):
            return Reply(skills.system_info(), "system")
        if "screenshot" in t:
            return Reply(skills.screenshot(), "screenshot")
        if "joke" in t:
            return Reply(skills.joke(), "joke")
        if "quote" in t or "motivate" in t:
            return Reply(skills.quote(), "quote")

        # volume
        if t in ("mute", "unmute"):
            return Reply(skills.set_volume(mute=(t == "mute")), "volume")
        m = re.match(r"(?:set )?volume(?: to)? (\d{1,3})$", t)
        if m:
            return Reply(skills.set_volume(level=int(m.group(1))), "volume")
        if t in ("volume up", "increase volume", "louder"):
            return Reply(skills.set_volume(delta=10), "volume")
        if t in ("volume down", "decrease volume", "quieter"):
            return Reply(skills.set_volume(delta=-10), "volume")

        # knowledge questions
        if re.match(r"(who|what|where|when|why|how|define|explain|tell me about)\b", t):
            return self._knowledge(original)

        # free chat: Gemini if configured, else knowledge, else honest
        return self._knowledge(original)


    # -- real actions: play / open / stop (never theory) -------------------
    def _actions(self, t: str, original: str) -> Reply | None:
        """Action commands, checked before knowledge/Gemini so 'open
        youtube and play paro song' plays the song instead of explaining
        Paro or claiming YouTube is not an installed app."""
        browser = getattr(self.settings, "browser", "brave")
        text = actions.normalize_command_text(original)
        text = re.sub(r"^(?:please\s+|can you\s+|could you\s+|will you\s+|"
                      r"i want to\s+|i wanna\s+)", "", text,
                      flags=re.IGNORECASE)
        low = text.lower().strip(" .!")

        # --- Stop: context aware -------------------------------------------
        # Speaking -> stop talking. Song playing -> pause the song.
        if low in ("stop talking", "stop speaking", "quiet", "be quiet",
                   "enough", "shut up", "stop it", "please stop",
                   "stop stop", "stop stop stop"):
            return Reply("Stopped.", "stop", action="stop_speaking")
        if low == "stop":
            if self.is_speaking():
                return Reply("Stopped.", "stop", action="stop_speaking")
            if self.media_playing and not self.media_paused:
                self.media_paused = True
                return Reply(actions.media_action("pause"), "media")
            return Reply(actions.media_action("pause"), "media")

        # --- Media transport while a song/video plays ----------------------
        media_map = {
            "pause": "pause", "pause music": "pause", "pause video": "pause",
            "pause song": "pause", "pause the song": "pause",
            "stop music": "pause", "stop video": "pause",
            "stop song": "pause", "stop the song": "pause",
            "resume": "resume", "resume music": "resume",
            "resume song": "resume", "play it": "resume",
            "next": "next", "next track": "next", "next song": "next",
            "next video": "next", "skip": "next", "skip song": "next",
            "previous": "previous", "previous track": "previous",
            "previous song": "previous", "prev": "previous",
            "mute": "mute", "mute song": "mute", "mute video": "mute",
            "unmute": "unmute", "unmute song": "unmute",
            "fullscreen": "fullscreen", "full screen": "fullscreen",
            "forward": "seek_forward", "seek forward": "seek_forward",
            "skip forward": "seek_forward", "fast forward": "seek_forward",
            "back": "seek_back", "seek back": "seek_back",
            "go back": "seek_back", "rewind": "seek_back",
        }
        if low in media_map:
            action = media_map[low]
            if action == "pause":
                self.media_paused = True
            elif action in ("resume", "next", "previous"):
                self.media_paused = False
                self.media_playing = True
            return Reply(actions.media_action(action), "media")
        if low in ("close youtube", "close tab", "close the tab",
                   "close video", "close song"):
            self.media_playing = False
            self.media_paused = False
            return Reply(actions.media_action("close_tab"), "media")
        if low == "play":
            self.media_paused = False
            return Reply(actions.media_action("resume"), "media")

        # --- Volume (louder/softer included) -------------------------------
        if low in ("volume up", "increase volume", "louder", "sound up"):
            return Reply(skills.set_volume(delta=10), "volume")
        if low in ("volume down", "decrease volume", "softer", "quieter",
                   "sound down"):
            return Reply(skills.set_volume(delta=-10), "volume")
        m = re.match(r"(?:set )?volume(?: to)? (\d{1,3})$", low)
        if m:
            return Reply(skills.set_volume(level=int(m.group(1))), "volume")

        # --- YouTube: every variant, before app lookup / theory ------------
        yt = actions.parse_youtube_command(text)
        if yt is not None:
            kind, query = yt
            if kind == "open":
                return Reply(actions.open_youtube_home(browser=browser),
                             "youtube_open")
            if kind == "search":
                return Reply(actions.youtube_search(query, browser=browser),
                             "youtube_search")
            reply_text = actions.play_youtube(query, browser=browser)
            self.media_playing = True
            self.media_paused = False
            m_title = re.match(r"Playing (.+) on YouTube", reply_text)
            self.last_youtube_title = m_title.group(1) if m_title else query
            return Reply(reply_text, "youtube_play")

        # --- Google / web search opens Brave search (real action) ----------
        m = re.match(r"(?:search google(?: for)?|google(?: search)?(?: for)?|"
                     r"search the web(?: for)?|web search(?: for)?)\s+(.+)$",
                     text, re.IGNORECASE)
        if m:
            return Reply(actions.web_search(m.group(1).strip(),
                                            browser=browser), "web_search")
        m = re.match(r"search\s+(?:for\s+)?(.+)$", text, re.IGNORECASE)
        if m and not re.match(r"(who|what|where|when|why|how)\b",
                              m.group(1).lower()):
            return Reply(actions.web_search(m.group(1).strip(),
                                            browser=browser), "web_search")

        # --- Repeat / now playing -------------------------------------------
        if low in ("repeat", "repeat that", "say that again", "say again",
                   "what did you say"):
            return Reply(self.last_reply_text or
                         "I have not said anything yet.", "repeat")
        if low in ("what song is playing", "what is playing",
                   "which song is this", "what video is playing",
                   "now playing"):
            if self.last_youtube_title:
                return Reply(f"Playing: {self.last_youtube_title}.",
                             "now_playing")
            return Reply("I do not know what is playing right now — "
                         "ask me to play a song and I will track it.",
                         "now_playing")

        # --- PC actions (destructive ones confirm first) --------------------
        if low in ("lock my pc", "lock pc", "lock computer",
                   "lock my computer", "lock the pc"):
            self._pending_confirm = "lock_pc"
            return Reply("Lock your PC now? Say yes to confirm, or "
                         "anything else to cancel.", "confirm")
        if low in ("cancel shutdown", "stop shutdown", "abort shutdown"):
            return Reply(actions.cancel_shutdown(), "shutdown_pc")
        m = re.match(r"(?:shutdown|shut down) (?:my )?(?:pc|computer|laptop)"
                     r"(?: in (\d+(?:\.\d+)?)\s*(minutes?|mins?|hours?|hrs?))?$",
                     low)
        if m:
            minutes = float(m.group(1) or 0)
            if m.group(2) and m.group(2).startswith("h"):
                minutes *= 60
            self._pending_confirm = "shutdown_pc"
            self._pending_shutdown_minutes = minutes
            when = f"in {minutes:g} minutes" if minutes else "now"
            return Reply(f"Shut down your PC {when}? Say yes to confirm, "
                         "or anything else to cancel.", "confirm")

        # --- Open an app or a site, for real --------------------------------
        m = re.match(r"open\s+(.+)$", text, re.IGNORECASE)
        if m:
            target = re.sub(r"\s+please$", "", m.group(1).strip(),
                            flags=re.IGNORECASE)
            target = re.sub(r"\s+in\s+brave(?:\s+browser)?$", "", target,
                            flags=re.IGNORECASE)
            low_target = target.lower()
            if low_target in ("youtube", "you tube"):
                return Reply(actions.open_youtube_home(browser=browser),
                             "youtube_open")
            if not low_target.endswith(" web") and \
                    actions.match_app(target) is not None:
                return Reply(actions.open_app(target), "open")
            if low_target in actions.SITES or actions.valid_url(target):
                return Reply(actions.open_site(target, browser=browser),
                             "open")
            # A bare word that is not an app/site: try Start Menu/app
            # lookup, but never claim a known site is a missing app.
            return Reply(actions.open_app(target), "open")
        return None

    def _reminder(self, t: str, original: str) -> Reply:
        is_timer = "timer" in t
        seconds = parse_duration(t)
        clock = parse_clock(t)
        m = re.search(r"\bto (.+)$", original, re.IGNORECASE)
        task = m.group(1).strip() if m else ("Timer finished" if is_timer else "Reminder")
        if seconds:
            due = time.time() + seconds
            when = f"in {format_number(seconds / 60) if seconds >= 60 else format_number(seconds)} " \
                   f"{'minutes' if seconds >= 60 else 'seconds'}"
        elif clock:
            due = clock.timestamp()
            when = f"at {clock:%I:%M %p}"
        else:
            return Reply("Tell me when — like: remind me in 10 minutes to drink water, "
                         "or remind me at 5 pm to call mom.", "reminder")
        self.memory.add_reminder(task, due)
        self.start_scheduler()
        return Reply(f"Done. I will remind you {when}: {task}", "reminder")

    def _knowledge(self, question: str) -> Reply:
        s = self.settings
        if s.gemini_api_key and s.allow_network:
            answer = knowledge.gemini_answer(
                s, question, self.memory.recent(), self.memory.all_facts())
            if answer:
                return Reply(answer, "gemini")
        if s.allow_network:
            cleaned = re.sub(r"^(who is|what is|where is|when was|why is|how does|"
                             r"define|explain|tell me about)\s+", "",
                             question.lower().strip(" ?"))
            answer = knowledge.duckduckgo_answer(question) or \
                knowledge.wikipedia_answer(cleaned)
            if answer:
                return Reply(answer, "knowledge")
        if s.gemini_api_key:
            return Reply("I could not reach my AI brain or the web just now. "
                         "Check the internet connection and try again.", "offline")
        return Reply(
            "I do not have an answer for that yet. Add a free GEMINI_API_KEY in the "
            ".env file to unlock full AI chat, or ask me to search the web for it. "
            "Type help to see everything I can already do offline.", "offline")
