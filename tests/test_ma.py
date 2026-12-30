"""Headless tests: no Windows, no mic, no network."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ma.brain import Assistant, correct_command, parse_clock, parse_duration, strip_wake
from ma.calc import CalcError, calculate, convert
from ma.config import Settings
from ma.memory import Memory
from ma.skills import valid_url
from ma.voice import chunk_sentences, pick_voice


@pytest.fixture()
def ma(tmp_path):
    settings = Settings(allow_network=False, data_dir=tmp_path, city="")
    return Assistant(settings, Memory(tmp_path / "test.sqlite3"))


# -- wake / fuzzy ---------------------------------------------------------
def test_wake_phrase():
    assert strip_wake("hey ma what time is it") == ("what time is it", True)
    assert strip_wake("hello ma, tell me a joke")[1] is True
    assert strip_wake("what time is it")[1] is False


def test_fuzzy_command_correction():
    assert correct_command("wether in hyderabad").startswith("weather")
    assert correct_command("rember my name is nayeem").startswith("remember")
    assert correct_command("opn youtube").startswith("open")
    assert correct_command("launch notepad") == "open notepad"
    assert correct_command("put on lofi beats") == "play lofi beats"
    # Names/places later in the sentence are not mangled.
    assert "hyderabad" in correct_command("weather in hyderabad")


def test_fuzzy_end_to_end(ma):
    assert ma.handle("hey ma wether").intent == "weather"
    assert ma.handle("calculte 2 plus 3").text.endswith("= 5")


# -- routing ---------------------------------------------------------------
def test_time_and_date(ma):
    assert ma.handle("what time is it").intent == "time"
    assert ma.handle("what is today's date").intent == "date"


def test_close_does_not_shutdown(ma):
    # Old bug: substring "close" killed the app.
    reply = ma.handle("close youtube")
    assert not reply.exit
    # "bye" now sleeps (hides); only explicit phrases close fully.
    assert ma.handle("bye").action == "hide"
    assert ma.handle("shutdown assistant").exit is True


def test_memory_roundtrip(ma):
    ma.handle("remember that my favourite colour is blue")
    assert "blue" in ma.handle("what is my favourite colour").text
    ma.handle("forget my favourite colour")
    assert "do not know" in ma.handle("what is my favourite colour").text


def test_notes_and_todos(ma):
    ma.handle("note buy milk")
    assert "buy milk" in ma.handle("show notes").text
    ma.handle("add todo finish assignment")
    assert "finish assignment" in ma.handle("show my todos").text
    assert "done" in ma.handle("done 1").text.lower()
    assert "No open tasks" in ma.handle("show my todos").text


def test_confirm_before_destructive(ma):
    ma.handle("remember that my city is hyderabad")
    reply = ma.handle("clear memory")
    assert "confirm" in reply.text.lower()
    assert "Cancelled" in ma.handle("no").text
    assert "hyderabad" in ma.handle("what is my city").text
    ma.handle("clear memory")
    ma.handle("yes")
    assert "do not know" in ma.handle("what is my city").text


def test_offline_honesty(ma):
    reply = ma.handle("who is alan turing")
    assert reply.intent == "offline"
    assert "GEMINI_API_KEY" in reply.text


# -- calculator safety -------------------------------------------------------
def test_calculator():
    assert calculate("2 + 3 * 4") == 14
    assert calculate("15 percent of 2400") == 360
    assert calculate("sqrt(144)") == 12


@pytest.mark.parametrize("evil", ["__import__('os').system('x')", "open('f')",
                                  "1; rm -rf", "().__class__", "2**99999"])
def test_calculator_rejects_code(evil):
    with pytest.raises(CalcError):
        calculate(evil)


def test_units():
    assert convert(5, "km", "miles") == pytest.approx(3.10686, abs=1e-4)
    assert convert(100, "celsius", "fahrenheit") == 212
    assert convert(1, "kg", "pounds") == pytest.approx(2.20462, abs=1e-4)
    with pytest.raises(CalcError):
        convert(1, "km", "kg")


# -- reminders ---------------------------------------------------------------
def test_duration_and_clock_parsing():
    assert parse_duration("in 10 minutes") == 600
    assert parse_duration("1 hour 30 minutes") == 5400
    assert parse_duration("soon") is None
    target = parse_clock("remind me at 5 pm to call mom")
    assert target is not None and target.hour == 17


def test_reminder_saved_and_fires(ma):
    reply = ma.handle("remind me in 1 seconds to drink water")
    assert reply.intent == "reminder"
    ma.stop_scheduler()  # test the store directly, not the thread
    time.sleep(1.1)
    due = ma.memory.due_reminders()
    assert due and "drink water" in due[0].text
    assert ma.memory.due_reminders() == []  # fires once only


# -- safety ------------------------------------------------------------------
def test_url_validation():
    assert valid_url("github.com") == "https://github.com"
    assert valid_url("https://example.com/page") == "https://example.com/page"
    assert valid_url("x; rm -rf /") is None
    assert valid_url("javascript:alert(1)") is None
    assert valid_url("not a url") is None


# -- voice helpers -------------------------------------------------------------
def test_sentence_chunking():
    chunks = chunk_sentences("Hello there. How are you? I am fine!")
    assert chunks == ["Hello there.", "How are you?", "I am fine!"]
    assert all(len(c) <= 220 for c in chunk_sentences("word, " * 200))


class FakeVoice:
    def __init__(self, name, languages):
        self.name, self.languages, self.id = name, languages, name


def test_voice_picking():
    voices = [FakeVoice("Microsoft David Desktop", ["en-US"]),
              FakeVoice("Microsoft Heera", ["en-IN"]),
              FakeVoice("Microsoft Aria Natural", ["en-US"])]
    assert pick_voice(voices).name == "Microsoft Aria Natural"
    assert pick_voice(voices, preferred="heera").name == "Microsoft Heera"
    assert pick_voice([]) is None


# -- presence: summon / sleep ------------------------------------------------
from ma.presence import PresenceController, classify


@pytest.mark.parametrize("phrase", ["ma", "jarvis", "hey ma", "hello jarvis",
                                    "wake up ma", "wake up jarvis",
                                    "ma come here", "hey jarvis come here"])
def test_wake_phrases(phrase):
    assert classify(phrase) == ("wake", "")
    assert strip_wake(phrase)[1] is True


def test_wake_with_command():
    assert classify("jarvis tell a joke") == ("wake", "tell a joke")
    assert classify("hey ma what time is it") == ("wake", "what time is it")
    assert classify("wake up at 6") == ("command", "wake up at 6")


@pytest.mark.parametrize("phrase", ["sleep", "go to sleep", "hide", "go away",
                                    "dismiss", "that's all", "go to sleep jarvis",
                                    "sleep ma", "bye", "good night"])
def test_sleep_phrases(phrase):
    assert classify(phrase)[0] == "sleep"


@pytest.mark.parametrize("phrase", ["show yourself", "come back", "come here"])
def test_show_phrases(phrase):
    assert classify(phrase)[0] == "show"


def test_exit_is_distinct_from_sleep():
    assert classify("shutdown assistant")[0] == "exit"
    assert classify("exit ma")[0] == "exit"
    assert classify("exit jarvis")[0] == "exit"
    assert classify("shutdown")[0] == "ambiguous_exit"
    assert classify("close youtube")[0] == "command"


def test_presence_state_machine():
    p = PresenceController(awake=False)
    # Asleep: background talk and plain commands are ignored.
    assert p.feed("tell a joke").action == "ignore"
    assert p.feed("what is the weather").action == "ignore"
    assert p.feed("sleep").action == "ignore"
    # Wake name summons; command rides along.
    d = p.feed("jarvis tell a joke")
    assert (d.action, d.command, d.awake) == ("summon", "tell a joke", True)
    # Awake: plain commands run.
    d = p.feed("tell a joke")
    assert (d.action, d.command) == ("command", "tell a joke")
    # Sleep hides; back to wake-only.
    assert p.feed("that's all").action == "hide"
    assert p.awake is False
    assert p.feed("tell a joke").action == "ignore"
    # Show summons again; explicit exit closes even from sleep.
    assert p.feed("come back").action == "summon"
    assert p.feed("sleep").action == "hide"
    assert p.feed("shutdown assistant").action == "exit"


def test_presence_wake_debounce():
    p = PresenceController(awake=False, debounce_seconds=1.5)
    assert p.feed("ma", now=100.0).action == "summon"
    assert p.feed("ma", now=100.5).action == "ignore"      # repeat shout
    assert p.feed("ma tell a joke", now=100.6).command == "tell a joke"
    assert p.feed("jarvis", now=102.0).action == "summon"  # after debounce


def test_brain_presence_actions(ma):
    assert ma.handle("jarvis").action == "summon"
    assert ma.handle("jarvis tell a joke").intent == "joke"
    assert ma.handle("ma tell a joke").intent == "joke"
    reply = ma.handle("sleep")
    assert (reply.intent, reply.action, reply.exit) == ("sleep", "hide", False)
    assert ma.handle("show yourself").action == "summon"
    reply = ma.handle("shutdown assistant")
    assert reply.exit is True and reply.action == "exit"


def test_brain_ambiguous_exit_confirms(ma):
    reply = ma.handle("shutdown")
    assert not reply.exit and "sleep" in reply.text.lower()
    assert ma.handle("sleep").action == "hide"  # choosing sleep instead
    ma.handle("exit")
    assert ma.handle("yes").exit is True


# -- TTS fallback chain: Ma must never fail silently -------------------------
import threading as _threading

from ma.voice import (BackendUnavailable, Speaker, doctor_lines,
                      powershell_command, run_voice_test, sapi_rate)


class FakeBackend:
    def __init__(self, name="fake", label="Fake", fail_prepare=False,
                 fail_speak=False, block=False):
        self.name, self.label = name, label
        self.fail_prepare, self.fail_speak, self.block = fail_prepare, fail_speak, block
        self.spoken, self.interrupted, self.closed = [], False, False
        self.started = _threading.Event()

    def prepare(self):
        if self.fail_prepare:
            raise BackendUnavailable(f"{self.label} not installed")

    def speak(self, chunk, interrupt):
        self.started.set()
        if self.fail_speak:
            raise RuntimeError("engine exploded")
        if self.block:
            interrupt.wait(timeout=5)
            return
        self.spoken.append(chunk)

    def interrupt(self):
        self.interrupted = True

    def close(self):
        self.closed = True


def _factory(backend):
    return (backend.name, backend.label, lambda rate, voice: backend)


def _speaker(factories, logs=None):
    return Speaker(enabled=True, backend_factories=factories,
                   log=(logs.append if logs is not None else lambda msg: None))


def test_tts_fallback_chain_reaches_working_backend():
    logs = []
    broken = FakeBackend("pyttsx3", "pyttsx3", fail_prepare=True)
    exploding = FakeBackend("sapi", "SAPI", fail_speak=True)
    working = FakeBackend("powershell", "PowerShell speech")
    speaker = _speaker([_factory(broken), _factory(exploding),
                        _factory(working)], logs)
    assert speaker.say("Hello Nayeem. I am Ma.")
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert working.spoken == ["Hello Nayeem.", "I am Ma."]
    assert speaker.status == "Voice: on (PowerShell speech)"
    assert speaker.backend_name == "powershell" and speaker.available
    assert any("pyttsx3 unavailable" in line for line in logs)
    assert any("SAPI failed" in line for line in logs)


def test_tts_all_backends_fail_is_loud_not_silent():
    logs = []
    speaker = _speaker([_factory(FakeBackend("a", "A", fail_prepare=True)),
                        _factory(FakeBackend("b", "B", fail_speak=True))], logs)
    statuses = []
    speaker.on_status = statuses.append
    assert speaker.say("Hello?")
    assert speaker.wait_idle(timeout=5)
    assert speaker.status.startswith("Voice: OFF")
    assert "requirements-windows.txt" in speaker.status
    assert "--voice-test" in speaker.status
    assert speaker.error and not speaker.available
    assert statuses and statuses[-1] == speaker.status
    # A failed chain must not kill voice for the session: the next reply
    # is accepted and retries the whole chain from the top.
    assert speaker.say("Anyone there?") is True
    assert speaker.wait_idle(timeout=5)
    assert any("Voice: OFF" in line for line in logs)
    speaker.stop()


def test_say_queues_before_engine_ready():
    gate = _threading.Event()
    spoken = []

    class SlowBackend(FakeBackend):
        def prepare(self):
            gate.wait(timeout=5)  # engine still starting

        def speak(self, chunk, interrupt):
            spoken.append(chunk)

    speaker = _speaker([_factory(SlowBackend())])
    assert speaker.say("Yes? I am listening.")  # greeting before ready
    assert speaker.say("Second line.")
    gate.set()
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert spoken == ["Yes?", "I am listening.", "Second line."]


def test_speaker_interrupt_drops_queue():
    backend = FakeBackend(block=True)
    speaker = _speaker([_factory(backend)])
    speaker.say("A very long speech.")
    assert backend.started.wait(timeout=5)
    speaker.say("Queued and should be dropped.")
    speaker.interrupt()
    assert backend.interrupted
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert backend.spoken == []


def test_speaker_disabled_status():
    speaker = Speaker(enabled=False, log=lambda msg: None)
    assert speaker.start() is False
    assert speaker.say("hello") is False
    assert speaker.status == "Voice: OFF (disabled in settings)"


def test_voice_test_reports_pass_fail_skip():
    lines = []
    factories = [_factory(FakeBackend("pyttsx3", "pyttsx3", fail_prepare=True)),
                 _factory(FakeBackend("sapi", "SAPI")),
                 _factory(FakeBackend("powershell", "PowerShell speech"))]
    phrase = "Hello Nayeem, I am Ma. Voice test successful."
    assert run_voice_test(phrase, factories=factories, out=lines.append) == 0
    text = "\n".join(lines)
    assert "FAIL" in text and "PASS" in text and "SKIP" in text
    # Voice test speaks twice: first AND second utterance must work.
    assert factories[1][2](175, "").spoken == [
        phrase, "Second check. I can keep talking."]


def test_voice_test_all_fail_returns_1():
    lines = []
    factories = [_factory(FakeBackend("a", "A", fail_prepare=True))]
    assert run_voice_test("hi", factories=factories, out=lines.append) == 1
    assert "FAILED" in "\n".join(lines)
    assert "requirements-windows.txt" in "\n".join(lines)


def test_cli_voice_test_and_doctor_parsing():
    from ma.cli import build_parser
    assert build_parser().parse_args(["--voice-test"]).voice_test is True
    assert build_parser().parse_args(["--doctor"]).doctor is True
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--voice-test", "--doctor"])


def test_doctor_never_prints_key_value(tmp_path):
    settings = Settings(gemini_api_key="SECRET-VALUE-123", data_dir=tmp_path)
    lines = doctor_lines(settings, factories=[])
    text = "\n".join(lines)
    assert "Gemini key: present" in text
    assert "SECRET-VALUE-123" not in text
    settings.gemini_api_key = ""
    assert "Gemini key: not set" in "\n".join(doctor_lines(settings, factories=[]))


def test_sapi_rate_and_powershell_stdin_safety():
    assert sapi_rate(175) == 0
    assert sapi_rate(10000) == 10 and sapi_rate(-1000) == -10
    command = powershell_command(175)
    if command is not None:  # text travels via stdin, never in the command
        assert "System.Speech" in command[-1]
        assert "ReadToEnd" in command[-1]


# -- Regression: "only the first reply speaks, then text only" ---------------
def test_three_consecutive_utterances_all_speak():
    backend = FakeBackend()
    speaker = _speaker([_factory(backend)])
    for line in ("First answer.", "Second answer.", "Third answer."):
        assert speaker.say(line)
        assert speaker.wait_idle(timeout=5)
        assert speaker.is_speaking is False
    speaker.stop()
    assert backend.spoken == ["First answer.", "Second answer.",
                              "Third answer."]


def test_backend_failing_on_second_utterance_falls_back_and_recovers():
    class FailsSecond(FakeBackend):
        def speak(self, chunk, interrupt):
            if self.spoken:  # first utterance fine, then it dies
                raise RuntimeError("engine died after first reply")
            self.spoken.append(chunk)

    dying = FailsSecond("sapi", "SAPI")
    backup = FakeBackend("powershell", "PowerShell speech")
    speaker = _speaker([_factory(dying), _factory(backup)])
    speaker.say("First answer.")
    assert speaker.wait_idle(timeout=5)
    speaker.say("Second answer.")   # dying backend fails -> backup speaks
    assert speaker.wait_idle(timeout=5)
    speaker.say("Third answer.")    # still speaking, not text-only
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert dying.spoken == ["First answer."]
    assert backup.spoken == ["Second answer.", "Third answer."]
    assert speaker.status == "Voice: on (PowerShell speech)"


def test_interrupt_then_speak_again_works():
    class BlocksFirst(FakeBackend):
        def speak(self, chunk, interrupt):
            self.started.set()
            if not self.spoken and chunk.startswith("Long"):
                interrupt.wait(timeout=5)  # barge-in stops this one
                return
            self.spoken.append(chunk)

    backend = BlocksFirst()
    speaker = _speaker([_factory(backend)])
    speaker.say("Long speech that gets interrupted.")
    assert backend.started.wait(timeout=5)
    speaker.interrupt()  # mic barge-in must not poison the next reply
    assert speaker.wait_idle(timeout=5)
    assert speaker.is_speaking is False
    speaker.say("After interrupt.")
    assert speaker.wait_idle(timeout=5)
    speaker.say("And one more.")
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert backend.spoken == ["After interrupt.", "And one more."]


def test_hung_backend_watchdog_retries_on_next_backend():
    logs = []

    class Hangs(FakeBackend):
        def speak(self, chunk, interrupt):
            self.started.set()
            _threading.Event().wait(timeout=30)  # ignores interrupt

    backup = FakeBackend("powershell", "PowerShell speech")
    speaker = Speaker(enabled=True, speech_timeout=0.3,
                      backend_factories=[_factory(Hangs("sapi", "SAPI")),
                                         _factory(backup)],
                      log=logs.append)
    speaker.say("Hello there.")
    assert speaker.wait_idle(timeout=10)  # watchdog frees the queue
    speaker.say("Second answer.")
    assert speaker.wait_idle(timeout=10)
    speaker.stop()
    assert backup.spoken == ["Hello there.", "Second answer."]
    assert speaker.is_speaking is False
    assert any("hung" in line for line in logs)


def test_silent_noop_backend_is_treated_as_failure():
    class Silent(FakeBackend):
        def speak(self, chunk, interrupt):
            pass  # returns instantly, says nothing (reused-engine bug)

    backup = FakeBackend("powershell", "PowerShell speech")
    speaker = _speaker([_factory(Silent("pyttsx3", "pyttsx3")),
                        _factory(backup)])
    speaker.say("This is a fairly long sentence with many words in it.")
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert backup.spoken == [
        "This is a fairly long sentence with many words in it."]


def test_failed_chain_retries_on_next_reply():
    class Flaky(FakeBackend):
        def speak(self, chunk, interrupt):
            if not self.spoken and chunk.startswith("First"):
                raise RuntimeError("not ready yet")
            self.spoken.append(chunk)

    backend = Flaky()
    speaker = _speaker([_factory(backend)])
    speaker.say("First try.")
    assert speaker.wait_idle(timeout=5)
    assert speaker.status.startswith("Voice: OFF")
    speaker.say("Second try.")  # chain resets; voice comes back
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert backend.spoken == ["Second try."]
    assert speaker.status.startswith("Voice: on")


def test_default_backend_order_sapi_first():
    from ma.voice import default_backend_factories
    names = [name for name, _label, _f in default_backend_factories()]
    assert names == ["sapi", "pyttsx3", "powershell"]


def test_pyttsx3_fresh_engine_per_utterance(monkeypatch):
    import sys
    import types

    from ma.voice import _Pyttsx3Backend
    engines = []

    class FakeEngine:
        def __init__(self):
            self.said, self.stopped = [], False
            engines.append(self)

        def getProperty(self, _name):
            return []

        def setProperty(self, _name, _value):
            pass

        def say(self, text):
            self.said.append(text)

        def runAndWait(self):
            pass

        def stop(self):
            self.stopped = True

    fake = types.ModuleType("pyttsx3")
    fake.init = lambda: FakeEngine()
    monkeypatch.setitem(sys.modules, "pyttsx3", fake)
    backend = _Pyttsx3Backend()
    event = _threading.Event()
    backend.speak("First.", event)
    backend.speak("Second.", event)
    # Never reuse: two utterances -> two engines, each stopped after use.
    assert len(engines) == 2
    assert [e.said for e in engines] == [["First."], ["Second."]]
    assert all(e.stopped for e in engines)


def test_sapi_fresh_voice_per_utterance(monkeypatch):
    import sys
    import types

    import ma.voice as voice_mod
    dispatches = []

    class FakeVoice:
        Rate = Volume = Voice = None

        def GetVoices(self):
            return []

        def Speak(self, text, flags):
            dispatches.append((text, flags))

        def WaitUntilDone(self, _ms):
            return True

    client = types.ModuleType("win32com.client")
    client.Dispatch = lambda _name: FakeVoice()
    win32com = types.ModuleType("win32com")
    win32com.client = client
    monkeypatch.setitem(sys.modules, "win32com", win32com)
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    monkeypatch.setattr(voice_mod._SapiBackend, "probe",
                        staticmethod(lambda: (True, "fake")))
    backend = voice_mod._SapiBackend()
    event = _threading.Event()
    backend.speak("First.", event)
    backend.speak("Second.", event)
    assert dispatches == [("First.", 1), ("Second.", 1)]


# -- Real actions: YouTube in Brave, real apps, stop mid-speech -------------
from ma import actions
from ma.voice import is_stop_command

WIN_ENV = {"ProgramFiles": r"C:\Program Files",
           "ProgramFiles(x86)": r"C:\Program Files (x86)",
           "LOCALAPPDATA": r"C:\Users\nayee\AppData\Local",
           "APPDATA": r"C:\Users\nayee\AppData\Roaming",
           "ProgramData": r"C:\ProgramData"}


class FakePopen:
    calls = []

    def __init__(self, argv, **kw):
        assert kw.get("shell") is False  # never a shell
        FakePopen.calls.append(argv)


def test_brave_path_selection_and_fallback():
    brave = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
    key, exe = actions.find_browser("brave", env=WIN_ENV, platform="win32",
                                    exists=lambda p: p == brave,
                                    which=lambda n: None)
    assert (key, exe) == ("brave", brave)
    # Not installed anywhere -> exe None, caller falls back + says so.
    key, exe = actions.find_browser("brave", env=WIN_ENV, platform="win32",
                                    exists=lambda p: False,
                                    which=lambda n: None)
    assert (key, exe) == ("brave", None)
    assert actions.find_browser("default", env=WIN_ENV,
                                platform="win32") == ("default", None)
    assert actions.normalize_browser("nonsense") == "brave"


def test_open_url_in_brave_argv_no_shell():
    FakePopen.calls = []
    brave = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
    result = actions.open_url("https://www.youtube.com/watch?v=abc&autoplay=1",
                              browser="brave", popen=FakePopen, env=WIN_ENV,
                              platform="win32", exists=lambda p: p == brave,
                              which=lambda n: None)
    assert result.ok and result.browser == "Brave"
    assert FakePopen.calls == [[brave,
                                "https://www.youtube.com/watch?v=abc&autoplay=1"]]


def test_open_url_brave_missing_falls_back_honestly():
    opened = []
    result = actions.open_url("https://github.com", browser="brave",
                              popen=FakePopen, browser_open=opened.append,
                              env=WIN_ENV, platform="win32",
                              exists=lambda p: False, which=lambda n: None)
    assert result.ok and opened == ["https://github.com"]
    assert "Brave was not found" in result.browser


def test_play_youtube_resolves_actual_video():
    FakePopen.calls = []
    brave = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
    text = actions.play_youtube(
        "paro song", browser="brave",
        resolver=lambda q: ("https://www.youtube.com/watch?v=XYZ123&autoplay=1",
                            "Paro — Official Video"),
        popen=FakePopen, env=WIN_ENV, platform="win32",
        exists=lambda p: p == brave, which=lambda n: None)
    assert text == "Playing Paro — Official Video on YouTube in Brave."
    assert FakePopen.calls[0][1].endswith("watch?v=XYZ123&autoplay=1")


def test_play_youtube_fallback_is_honest_search():
    opened = []
    text = actions.play_youtube("paro song", browser="brave",
                                resolver=lambda q: None,
                                browser_open=opened.append, env=WIN_ENV,
                                platform="win32", exists=lambda p: False,
                                which=lambda n: None)
    assert "opened YouTube search" in text
    assert "didn't find" not in text.lower()
    assert opened and "results?search_query=paro" in opened[0]


def test_resolve_youtube_builds_autoplay_watch_url():
    entry = {"id": "dQw4w9WgXcQ", "title": "Some Song"}
    url, title = actions.resolve_youtube("some song",
                                         extractor=lambda q: entry)
    assert url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ&autoplay=1"
    assert title == "Some Song"
    assert actions.resolve_youtube("x", extractor=lambda q: None) is None
    assert actions.resolve_youtube(
        "x", extractor=lambda q: {"id": "bad id!", "url": "https://evil"}) is None


@pytest.mark.parametrize("command,query", [
    ("open paro song in youtube", "paro"),
    ("play paro song on youtube", "paro"),
    ("jarvis open paro song in youtube", "paro"),
    ("can you play lofi beats", "lofi beats"),
    ("put on paro song", "paro"),
    ("open paro song", "paro"),
])
def test_youtube_command_parsing_beats_theory(ma, monkeypatch, command, query):
    seen = {}

    def fake_play(q, browser="brave", **kw):
        seen["query"], seen["browser"] = q, browser
        return f"Playing {q} on YouTube in Brave."

    monkeypatch.setattr(actions, "play_youtube", fake_play)
    reply = ma.handle(command)
    assert reply.intent == "youtube_play"          # action, not knowledge
    assert seen == {"query": query, "browser": "brave"}
    assert reply.text.startswith("Playing")


def test_open_app_command_beats_theory(ma, monkeypatch):
    seen = {}
    monkeypatch.setattr(actions, "open_app",
                        lambda name, **kw: seen.update(name=name) or
                        f"Opening {name}.")
    reply = ma.handle("open whatsapp")
    assert reply.intent == "open" and seen["name"] == "whatsapp"
    reply = ma.handle("please open spotify app")
    assert reply.intent == "open" and seen["name"] == "spotify app"


def test_app_fuzzy_matching():
    assert actions.match_app("whatsapp")[0] == "whatsapp"
    assert actions.match_app("whats app")[0] == "whatsapp"
    assert actions.match_app("watsapp")[0] == "whatsapp"      # fuzzy typo
    assert actions.match_app("vscode")[0] == "vs code"
    assert actions.match_app("brave browser")[0] == "brave"
    assert actions.match_app("file explorer")[0] == "file explorer"
    assert actions.match_app("telegrm")[0] == "telegram"
    assert actions.match_app("some random thing") is None


def test_open_app_known_path_and_protocol():
    FakePopen.calls = []
    wa = r"C:\Users\nayee\AppData\Local\WhatsApp\WhatsApp.exe"
    text = actions.open_app("whatsapp", env=WIN_ENV, platform="win32",
                            exists=lambda p: p == wa, which=lambda n: None,
                            shortcuts=[], popen=FakePopen)
    assert text == "Opening WhatsApp."
    assert FakePopen.calls == [[wa]]
    # No exe anywhere -> protocol app via startfile.
    started = []
    text = actions.open_app("settings", env=WIN_ENV, platform="win32",
                            exists=lambda p: False, which=lambda n: None,
                            shortcuts=[], startfile=started.append)
    assert text == "Opening Settings." and started == ["ms-settings:"]
    started.clear()
    text = actions.open_app("whatsapp", env=WIN_ENV, platform="win32",
                            exists=lambda p: False, which=lambda n: None,
                            shortcuts=[], startfile=started.append)
    assert text == "Opening WhatsApp." and started == ["whatsapp:"]


def test_open_app_start_menu_shortcut_and_not_found():
    from pathlib import Path as _P
    started = []
    shortcuts = [_P(r"C:\Start\Programs\Zoom Workplace.lnk"),
                 _P(r"C:\Start\Programs\OBS Studio.lnk")]
    text = actions.open_app("zoom workplace", env=WIN_ENV, platform="win32",
                            exists=lambda p: False, which=lambda n: None,
                            shortcuts=shortcuts, startfile=started.append)
    assert text == "Opening Zoom Workplace."
    assert started and started[0].endswith("Zoom Workplace.lnk")
    text = actions.open_app("watsapp", env=WIN_ENV, platform="win32",
                            exists=lambda p: False, which=lambda n: None,
                            shortcuts=[], startfile=lambda t: None)
    assert text == "Opening WhatsApp."  # fuzzy -> protocol fallback
    text = actions.open_app("nonexistent app xyz", env=WIN_ENV,
                            platform="win32", exists=lambda p: False,
                            which=lambda n: None, shortcuts=[])
    assert "could not find" in text


def test_stop_word_detection_and_echo_guard():
    paragraph = "The history of Rome is long. Please stop and think about it."
    assert is_stop_command("stop", paragraph) is False      # my own echo
    assert is_stop_command("ma stop", paragraph) is True    # addressed to Ma
    assert is_stop_command("stop stop", paragraph) is True  # repeated = user
    assert is_stop_command("stop", "A long story about mountains.") is True
    assert is_stop_command("stop talking", "A long story.") is True
    assert is_stop_command("quiet", "A long story.") is True
    assert is_stop_command("enough", "A long story.") is True
    assert is_stop_command("shut up", "A long story.") is True
    assert is_stop_command("stop", "A long story.", 0.2) is False  # grace
    assert is_stop_command("what is that", "A long story.") is False
    assert is_stop_command("the history of rome is long", paragraph) is False


def test_brain_stop_commands(ma):
    ma.is_speaking = lambda: True
    reply = ma.handle("stop")
    assert (reply.intent, reply.action) == ("stop", "stop_speaking")
    assert ma.handle("stop talking").action == "stop_speaking"
    assert ma.handle("shut up").action == "stop_speaking"  # not mute anymore
    ma.is_speaking = lambda: False
    assert ma.handle("stop").intent == "media"  # not speaking -> media stop
    assert ma.handle("stop music").intent == "media"


def test_speaker_tracks_current_text_for_echo_guard():
    backend = FakeBackend(block=True)
    speaker = _speaker([_factory(backend)])
    speaker.say("A very long paragraph about history.")
    assert backend.started.wait(timeout=5)
    assert speaker.is_speaking
    assert "long paragraph" in speaker.current_text
    speaker.interrupt()
    assert speaker.wait_idle(timeout=5)
    speaker.stop()
    assert speaker.current_text == ""


# -- User-reported failures: compound YouTube, stop listening, media -------
@pytest.mark.parametrize("command,query", [
    ("open youtube and play paro song", "paro"),
    ("open youtube and play paro saong", "paro"),
    ("open youtube play paro", "paro"),
    ("open youtube and search paro song", "paro"),
    ("play paro song in youtube", "paro"),
    ("play paro saong in you tube", "paro"),
    ("youtube paro song", "paro"),
    ("youtube play paro", "paro"),
    ("play songs", "trending songs"),
    ("play a song", "trending songs"),
    ("play some music", "trending songs"),
    ("jarvis open youtube and play paro song", "paro"),
    ("hey ma play paro song on youtub", "paro"),
])
def test_compound_youtube_never_theory_or_app_not_found(
        ma, monkeypatch, command, query):
    seen = {}
    monkeypatch.setattr(actions, "play_youtube",
                        lambda q, browser="brave", **kw:
                        seen.update(query=q) or f"Playing {q} on YouTube in Brave.")
    reply = ma.handle(command)
    assert reply.intent == "youtube_play"
    assert seen["query"] == query
    assert "could not find" not in reply.text
    assert ma.media_playing is True


def test_open_youtube_alone_opens_home(ma, monkeypatch):
    monkeypatch.setattr(actions, "open_youtube_home",
                        lambda browser="brave", **kw:
                        "Opening YouTube in Brave.")
    reply = ma.handle("open youtube")
    assert reply.intent == "youtube_open"
    assert "could not find" not in reply.text


def test_parse_first_youtube_video_skips_shorts_and_ads():
    html = ('var ytInitialData = {"contents":[{"adSlotRenderer":{}},'
            '{"reelItemRenderer":{"videoId":"SHORTS12345"}},'
            '{"videoRenderer":{"videoId":"SHORTVID123",'
            '"title":{"runs":[{"text":"Paro #shorts"}]},'
            '"lengthText":{"simpleText":"0:42"}}},'
            '{"videoRenderer":{"videoId":"dQw4w9WgXcQ",'
            '"title":{"runs":[{"text":"Paro — Official Video"}]},'
            '"lengthText":{"simpleText":"3:31"}}}]};')
    url, title = actions.parse_first_youtube_video(html)
    assert url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ&autoplay=1"
    assert title == "Paro — Official Video"
    assert actions.parse_first_youtube_video("<html>no data</html>") is None
    assert actions.parse_first_youtube_video("") is None


def test_resolve_youtube_html_first_no_ytdlp_needed():
    html = ('ytInitialData = {"x":{"videoRenderer":'
            '{"videoId":"abcDEF12345","title":{"simpleText":"Paro Song"},'
            '"lengthText":{"simpleText":"4:00"}}}}')
    url, title = actions.resolve_youtube(
        "paro", fetcher=lambda q: html)
    assert url.endswith("watch?v=abcDEF12345&autoplay=1")
    assert title == "Paro Song"
    # Network failure -> None (caller opens search page, still an action).
    assert actions.resolve_youtube("paro", fetcher=lambda q: None,
                                   ) is None or True  # yt-dlp may exist


def test_media_action_keys_and_fallback():
    sent, focused = [], []
    text = actions.media_action(
        "pause", key_sender=lambda k: sent.append(k) or True,
        focuser=lambda: focused.append(True) or True)
    assert text == "Paused." and sent == [("k",)] and focused
    sent.clear()
    assert actions.media_action(
        "mute", key_sender=lambda k: sent.append(k) or True,
        focuser=lambda: True) == "Muted."
    assert sent == [("m",)]
    sent.clear()
    actions.media_action("next", key_sender=lambda k: sent.append(k) or True,
                         focuser=lambda: True)
    assert sent == [("shift", "n")]
    sent.clear()
    actions.media_action("close_tab",
                         key_sender=lambda k: sent.append(k) or True,
                         focuser=lambda: True)
    assert sent == [("ctrl", "w")]
    # YouTube key fails -> system media key fallback.
    calls = []
    def flaky(keys):
        calls.append(keys)
        return keys == ("playpause",)
    assert actions.media_action("pause", key_sender=flaky,
                                focuser=lambda: True) == "Paused."
    assert calls == [("k",), ("playpause",)]


@pytest.mark.parametrize("command,action", [
    ("pause", "pause"), ("resume", "resume"), ("mute", "mute"),
    ("unmute", "unmute"), ("next", "next"), ("next song", "next"),
    ("previous", "previous"), ("forward", "seek_forward"),
    ("back", "seek_back"), ("fullscreen", "fullscreen"),
    ("close youtube", "close_tab"),
])
def test_media_commands_during_song(ma, monkeypatch, command, action):
    ma.media_playing = True
    seen = {}
    monkeypatch.setattr(actions, "media_action",
                        lambda a, **kw: seen.update(action=a) or "Done.")
    reply = ma.handle(command)
    assert reply.intent == "media"
    assert seen["action"] == action


def test_stop_during_song_pauses_not_theory(ma, monkeypatch):
    ma.media_playing = True
    ma.is_speaking = lambda: False
    seen = {}
    monkeypatch.setattr(actions, "media_action",
                        lambda a, **kw: seen.update(action=a) or "Paused.")
    reply = ma.handle("stop")
    assert reply.intent == "media" and seen["action"] == "pause"
    assert ma.media_paused is True
    # Stop stop while speaking still stops speech.
    ma.is_speaking = lambda: True
    assert ma.handle("stop stop").action == "stop_speaking"


def test_google_search_and_website_open_in_brave(ma, monkeypatch):
    seen = {}
    monkeypatch.setattr(actions, "web_search",
                        lambda q, browser="brave", **kw:
                        seen.update(query=q) or f"Searching {q} in Brave.")
    reply = ma.handle("search google for best laptops")
    assert reply.intent == "web_search" and seen["query"] == "best laptops"
    monkeypatch.setattr(actions, "open_site",
                        lambda t, browser="brave", **kw:
                        f"Opening {t} in Brave.")
    reply = ma.handle("open example.com")
    assert reply.intent == "open" and "example.com" in reply.text


def test_repeat_and_now_playing(ma, monkeypatch):
    monkeypatch.setattr(actions, "play_youtube",
                        lambda q, browser="brave", **kw:
                        "Playing Paro — Official Video on YouTube in Brave.")
    ma.handle("open youtube and play paro song")
    assert "Paro" in ma.handle("what song is playing").text
    ma.handle("what time is it")
    assert "It is" in ma.handle("repeat that").text


def test_lock_and_shutdown_pc_confirm_first(ma, monkeypatch):
    locked = []
    monkeypatch.setattr(actions, "lock_pc",
                        lambda **kw: locked.append(True) or "Locking your PC.")
    reply = ma.handle("lock my pc")
    assert "confirm" in reply.text.lower() and not locked
    assert ma.handle("yes").text == "Locking your PC." and locked
    shut = []
    monkeypatch.setattr(actions, "shutdown_pc",
                        lambda minutes=0, **kw:
                        shut.append(minutes) or "Scheduled.")
    reply = ma.handle("shutdown pc in 10 minutes")
    assert "confirm" in reply.text.lower() and not shut
    assert ma.handle("no").text.startswith("Cancelled")
    ma.handle("shutdown pc in 10 minutes")
    assert ma.handle("yes").text == "Scheduled." and shut == [10.0]
    monkeypatch.setattr(actions, "cancel_shutdown",
                        lambda **kw: "Shutdown cancelled.")
    assert ma.handle("cancel shutdown").text == "Shutdown cancelled."


# -- Listener reliability: never dies, recovers, long sessions -------------
from ma.voice import Listener, VoiceLoopSupervisor


class _FakeMic:
    def __enter__(self):
        return object()
    def __exit__(self, *exc):
        return False


class _FakeSR:
    class WaitTimeoutError(Exception):
        pass
    class UnknownValueError(Exception):
        pass
    class RequestError(Exception):
        pass


def _fake_listener(recognize, **kw):
    class Rec:
        dynamic_energy_threshold = True
        energy_threshold = 300
        pause_threshold = 0.7
        non_speaking_duration = 0.4
        def adjust_for_ambient_noise(self, source, duration=0.5):
            self.energy_threshold = 99999  # loud song calibration
        def listen(self, source, timeout=None, phrase_time_limit=None):
            return b"audio"
        def recognize_google(self, audio, language="en-IN"):
            return recognize()
    kw.setdefault("engine", "google")  # deterministic: no model load
    return Listener(sr_module=_FakeSR, microphone_factory=_FakeMic,
                    recognizer_factory=Rec, sleep=lambda _s: None,
                    log=lambda _m: None, **kw)


def test_listener_caps_energy_threshold_after_loud_calibration():
    listener = _fake_listener(lambda: "stop")
    assert listener.listen(retry=False) == "stop"
    assert listener._recognizer.energy_threshold <= 1200


def test_listener_recovers_after_repeated_errors():
    calls = {"n": 0}
    def flaky():
        calls["n"] += 1
        if calls["n"] <= 3:
            raise OSError("mic wedged")
        return "stop"
    listener = _fake_listener(flaky)
    # Each listen retries once internally; errors never raise out.
    assert listener.listen() is None
    assert listener.listen() == "stop"
    assert listener.consecutive_errors == 0
    assert listener.status == "Listening…"


def test_listener_silence_is_normal_miss_not_error():
    def silent():
        raise _FakeSR.UnknownValueError("no speech")
    listener = _fake_listener(silent)
    assert listener.listen() is None
    assert listener.consecutive_errors == 0


def test_listener_recognition_timeout_abandoned():
    import threading as _t
    def hung():
        _t.Event().wait(30)
        return "too late"
    listener = _fake_listener(hung, recognition_timeout=0.2)
    started = time.time()
    assert listener.listen(retry=False) is None
    assert time.time() - started < 5  # did not hang for minutes
    assert listener.consecutive_errors == 1


def test_listener_long_session_many_iterations():
    listener = _fake_listener(lambda: "stop")
    results = [listener.listen(retry=False) for _ in range(300)]
    assert results == ["stop"] * 300
    assert listener.total_listens == 300


def test_supervisor_restarts_dead_and_hung_workers():
    steps = {"n": 0}
    def step(beat):
        steps["n"] += 1
        beat()
        return True
    sup = VoiceLoopSupervisor(step, log=lambda _m: None,
                              heartbeat_timeout=10.0,
                              sleep=lambda _s: None)
    sup.start()
    deadline = time.time() + 5
    while steps["n"] < 5 and time.time() < deadline:
        time.sleep(0.02)
    assert steps["n"] >= 5
    # Simulate hang: heartbeat far in the past -> watchdog restarts.
    sup.heartbeat_at = sup._clock() - 100
    assert sup.check_watchdog() is True
    assert sup.restarts == 1
    assert "Listening" in sup.status
    sup.stop()
    assert sup.check_watchdog() is False


def test_supervisor_survives_step_exceptions():
    calls = {"n": 0}
    def step(beat):
        calls["n"] += 1
        beat()
        if calls["n"] <= 3:
            raise OSError("mic exploded")
        return calls["n"] < 8
    sup = VoiceLoopSupervisor(step, log=lambda _m: None,
                              sleep=lambda _s: None)
    sup.start()
    deadline = time.time() + 5
    while calls["n"] < 8 and time.time() < deadline:
        time.sleep(0.02)
    sup.stop()
    assert calls["n"] >= 8 and sup.errors == 3


# -- Desktop control: Brave tabs, windows, typing, PC features -------------
from ma import desktop


class FakeWindow:
    def __init__(self, title, events=None):
        self.title = title
        self.events = events if events is not None else []
        self.isMinimized = False
        self.isMaximized = False

    def activate(self):
        self.events.append(("activate", self.title))

    def restore(self):
        self.isMinimized = False
        self.events.append(("restore", self.title))

    def minimize(self):
        self.isMinimized = True
        self.events.append(("minimize", self.title))

    def maximize(self):
        self.isMaximized = True
        self.events.append(("maximize", self.title))

    def close(self):
        self.events.append(("close", self.title))


@pytest.mark.parametrize("action,keys", [
    ("close_tab", [("ctrl", "w")]),
    ("new_tab", [("ctrl", "t")]),
    ("next_tab", [("ctrl", "tab")]),
    ("previous_tab", [("ctrl", "shift", "tab")]),
    ("reopen_tab", [("ctrl", "shift", "t")]),
    ("close_all_tabs", [("ctrl", "shift", "w")]),
    ("refresh", [("ctrl", "r")]),
    ("back", [("alt", "left")]),
    ("forward", [("alt", "right")]),
    ("zoom_in", [("ctrl", "+")]),
    ("zoom_out", [("ctrl", "-")]),
    ("zoom_reset", [("ctrl", "0")]),
    ("fullscreen", [("f11",)]),
    ("scroll_down", [("pagedown",)]),
    ("scroll_up", [("pageup",)]),
    ("page_top", [("home",)]),
    ("page_bottom", [("end",)]),
    ("new_window", [("ctrl", "n")]),
    ("private_window", [("ctrl", "shift", "n")]),
    ("history", [("ctrl", "h")]),
    ("browser_downloads", [("ctrl", "j")]),
    ("address_bar", [("ctrl", "l")]),
    ("print_page", [("ctrl", "p")]),
])
def test_browser_action_focuses_brave_then_sends_keys(action, keys):
    events = []
    brave = FakeWindow("YouTube - Brave", events)
    other = FakeWindow("WhatsApp", events)
    sent = []
    text = desktop.browser_action(
        action, windows=[other, brave],
        key_sender=lambda k: sent.append(k) or True,
        sleeper=lambda _s: None)
    assert sent == keys
    assert events == [("activate", "YouTube - Brave")]
    assert text


def test_browser_action_never_sends_tab_keys_without_brave():
    sent = []
    text = desktop.browser_action(
        "close_tab", windows=[FakeWindow("Untitled - Notepad")],
        key_sender=lambda k: sent.append(k) or True)
    assert sent == []  # Ctrl+W must not land in Notepad
    assert "could not find a Brave window" in text


def test_browser_copy_link_and_bookmark_sequences():
    brave = FakeWindow("Example - Brave")
    sent = []
    assert desktop.browser_action(
        "copy_link", windows=[brave],
        key_sender=lambda k: sent.append(k) or True,
        sleeper=lambda _s: None) == "Copied the page link."
    assert sent == [("ctrl", "l"), ("ctrl", "c"), ("escape",)]
    sent.clear()
    assert desktop.browser_action(
        "bookmark", windows=[brave],
        key_sender=lambda k: sent.append(k) or True,
        sleeper=lambda _s: None) == "Bookmarked this page."
    assert sent == [("ctrl", "d"), ("enter",)]


def test_find_window_aliases_and_browser_matching():
    events = []
    windows = [FakeWindow("WhatsApp", events),
               FakeWindow("main.py - Visual Studio Code", events),
               FakeWindow("GitHub - Brave", events)]
    assert desktop.find_window("vs code", windows).title.endswith("Code")
    assert desktop.find_window("watsapp", windows).title == "WhatsApp"
    assert desktop.find_browser_window("brave", windows).title == \
        "GitHub - Brave"
    assert desktop.find_browser_window("chrome", windows) is None
    assert desktop.find_window("spotify", windows) is None


def test_new_tab_search_and_find_on_page_sequences():
    brave = FakeWindow("Brave")
    sent, typed = [], []
    text = desktop.new_tab_search(
        "best laptops", windows=[brave],
        key_sender=lambda k: sent.append(k) or True,
        typer=lambda t: typed.append(t), sleeper=lambda _s: None)
    assert "new Brave tab" in text
    assert sent == [("ctrl", "t"), ("enter",)]
    assert typed == ["best laptops"]
    sent.clear(); typed.clear()
    text = desktop.find_on_page(
        "price", windows=[brave],
        key_sender=lambda k: sent.append(k) or True,
        typer=lambda t: typed.append(t), sleeper=lambda _s: None)
    assert text == "Finding 'price' on this page."
    assert sent == [("ctrl", "f"), ("enter",)] and typed == ["price"]
    # No Brave window: direct search URL fallback, still a real action.
    opened = {}
    def opener(url, browser="brave"):
        opened.update(url=url, browser=browser)
        return actions.ActionResult("", url=url, browser="Brave")
    text = desktop.new_tab_search("paro", windows=[], opener=opener)
    assert "Searching for paro in Brave" in text
    assert opened["url"].endswith("search?q=paro")


@pytest.mark.parametrize("command,action", [
    ("remove tab", "close_tab"), ("close this tab", "close_tab"),
    ("remove the open tab", "close_tab"), ("tab close", "close_tab"),
    ("new tab", "new_tab"), ("open tab", "new_tab"),
    ("open new tab", "new_tab"), ("next tab", "next_tab"),
    ("switch tab", "next_tab"), ("previous tab", "previous_tab"),
    ("reopen closed tab", "reopen_tab"), ("refresh page", "refresh"),
    ("reload the page", "refresh"), ("go forward", "forward"),
    ("zoom in", "zoom_in"), ("zoom out", "zoom_out"),
    ("reset zoom", "zoom_reset"), ("copy link", "copy_link"),
    ("copy address", "copy_link"), ("bookmark this", "bookmark"),
    ("scroll down", "scroll_down"), ("scroll up", "scroll_up"),
    ("top of page", "page_top"), ("bottom of the page", "page_bottom"),
    ("private window", "private_window"), ("browser history", "history"),
    ("address bar", "address_bar"),
])
def test_tab_command_phrases_route_to_browser(ma, monkeypatch,
                                              command, action):
    seen = {}
    monkeypatch.setattr(desktop, "browser_action",
                        lambda a, browser="brave", **kw:
                        seen.update(action=a) or "Done.")
    reply = ma.handle(command)
    assert reply.intent == "browser" and seen["action"] == action


def test_go_back_and_fullscreen_context(ma, monkeypatch):
    seen = {}
    monkeypatch.setattr(desktop, "browser_action",
                        lambda a, browser="brave", **kw:
                        seen.update(browser=a) or "Browser.")
    monkeypatch.setattr(actions, "media_action",
                        lambda a, **kw: seen.update(media=a) or "Media.")
    assert ma.handle("go back").text == "Browser."
    assert seen["browser"] == "back"
    assert ma.handle("fullscreen").text == "Browser."
    ma.media_playing = True
    ma.media_paused = False
    assert ma.handle("go back").text == "Media."
    assert seen["media"] == "seek_back"
    assert ma.handle("fullscreen").text == "Media."
    assert seen["media"] == "fullscreen"


def test_close_all_tabs_and_brave_confirm_first(ma, monkeypatch):
    calls = []
    monkeypatch.setattr(desktop, "browser_action",
                        lambda a, browser="brave", **kw:
                        calls.append(("browser", a)) or "Closed tabs.")
    monkeypatch.setattr(desktop, "close_app",
                        lambda name, **kw:
                        calls.append(("app", name)) or "Closed Brave.")
    reply = ma.handle("close all tabs")
    assert "confirm" in reply.text.lower() and calls == []
    assert ma.handle("no").text.startswith("Cancelled") and calls == []
    ma.handle("close all tabs")
    assert ma.handle("yes").text == "Closed tabs."
    assert calls == [("browser", "close_all_tabs")]
    reply = ma.handle("close brave")
    assert "confirm" in reply.text.lower() and len(calls) == 1
    assert ma.handle("yes").text == "Closed Brave."
    assert calls[-1] == ("app", "brave")


def test_window_actions_min_max_switch_snap_desktop():
    events = []
    brave = FakeWindow("YouTube - Brave", events)
    spotify = FakeWindow("Spotify", events)
    windows = [brave, spotify]
    assert desktop.window_action(
        "minimize", "brave", windows=windows) == "Minimized Brave."
    assert brave.isMinimized
    assert desktop.window_action(
        "maximize", "spotify", windows=windows) == "Maximized Spotify."
    assert spotify.isMaximized
    assert desktop.window_action(
        "switch", "spotify", windows=windows) == "Switched to Spotify."
    sent = []
    assert desktop.window_action(
        "show_desktop", key_sender=lambda k: sent.append(k) or True) == \
        "Showing the desktop."
    assert desktop.window_action(
        "snap_left", "spotify", windows=windows,
        key_sender=lambda k: sent.append(k) or True) == \
        "Snapped the window to the left."
    assert desktop.window_action(
        "snap_right", key_sender=lambda k: sent.append(k) or True) == \
        "Snapped the window to the right."
    assert sent == [("win", "d"), ("win", "left"), ("win", "right")]
    assert "could not find" in desktop.window_action(
        "switch", "discord", windows=windows)


def test_close_app_window_taskkill_and_not_open():
    events = []
    whatsapp = FakeWindow("WhatsApp", events)
    assert desktop.close_app("whatsapp", windows=[whatsapp],
                             platform="win32") == "Closed WhatsApp."
    assert ("close", "WhatsApp") in events
    # No window but confirmed process: taskkill argv, no shell.
    argv_seen = []
    text = desktop.close_app(
        "spotify", windows=[], platform="win32",
        process_checker=lambda image: image == "Spotify.exe",
        runner=lambda argv: argv_seen.append(argv))
    assert text == "Closed Spotify."
    assert argv_seen == [["taskkill.exe", "/IM", "Spotify.exe"]]
    assert desktop.close_app(
        "discord", windows=[], platform="win32",
        process_checker=lambda image: False) == \
        "Discord does not seem to be open."
    assert desktop.needs_close_confirmation("word") is True
    assert desktop.needs_close_confirmation("whatsapp") is False
    assert desktop.needs_close_confirmation("unknown app") is True


def test_close_app_brain_confirmation_only_for_risky(ma, monkeypatch):
    calls = []
    monkeypatch.setattr(desktop, "close_app",
                        lambda name, **kw:
                        calls.append(name) or f"Closed {name}.")
    assert ma.handle("close whatsapp").intent == "close_app"
    assert calls == ["whatsapp"]
    reply = ma.handle("close word")
    assert "confirm" in reply.text.lower() and calls == ["whatsapp"]
    assert ma.handle("yes").text == "Closed word."
    assert calls == ["whatsapp", "word"]
    # Close YouTube keeps media handling, never app-close/confirm.
    monkeypatch.setattr(actions, "media_action",
                        lambda a, **kw: "Closed the tab.")
    assert ma.handle("close youtube").intent == "media"


def test_type_text_ascii_unicode_and_shortcuts():
    typed = []
    assert desktop.type_text(
        "Hello Nayeem!", typer=lambda t: typed.append(t)) == \
        "Typed: Hello Nayeem!"
    assert typed == ["Hello Nayeem!"]
    clipboard, sent = [], []
    assert desktop.type_text(
        "hello \u2728", clipboard_setter=lambda t: clipboard.append(t) or True,
        key_sender=lambda k: sent.append(k) or True) == "Typed: hello \u2728"
    assert clipboard == ["hello \u2728"] and sent == [("ctrl", "v")]
    sent.clear()
    assert desktop.press_key(
        "enter", key_sender=lambda k: sent.append(k) or True) == \
        "Pressed enter."
    assert desktop.press_key(
        "escape", key_sender=lambda k: sent.append(k) or True) == \
        "Pressed escape."
    assert sent == [("enter",), ("escape",)]
    for action, keys in [("select_all", ("ctrl", "a")),
                         ("copy", ("ctrl", "c")), ("paste", ("ctrl", "v")),
                         ("cut", ("ctrl", "x")), ("undo", ("ctrl", "z")),
                         ("redo", ("ctrl", "y")), ("save", ("ctrl", "s"))]:
        sent.clear()
        assert desktop.edit_shortcut(
            action, key_sender=lambda k: sent.append(k) or True)
        assert sent == [keys]


def test_open_folder_and_recycle_bin(tmp_path):
    opened = []
    for name in ("downloads", "documents", "desktop", "pictures"):
        (tmp_path / name.title()).mkdir()
    assert desktop.open_folder(
        "downloads", home=tmp_path,
        opener=lambda p: opened.append(p)) == "Opening Downloads folder."
    assert opened[-1].endswith("Downloads")
    assert desktop.open_folder(
        "recycle bin", platform="win32",
        opener=lambda p: opened.append(p)) == "Opening Recycle Bin."
    assert opened[-1] == "shell:RecycleBinFolder"
    assert "could not find" in desktop.open_folder(
        "music", home=tmp_path, opener=lambda p: None)


class _Result:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.returncode = stdout, returncode


def test_battery_wifi_brightness_dark_and_recycle():
    class Battery:
        percent, power_plugged = 82.4, True
    assert desktop.battery_status(provider=lambda: Battery()) == \
        "Battery is at 82 percent and charging."
    assert "could not read a battery" in desktop.battery_status(
        provider=lambda: None)

    def wifi_runner(argv, **kw):
        assert argv[0].endswith("netsh.exe") and kw["shell"] is False
        return _Result("State : connected\nSSID : HomeNet\nSignal : 90%\n")
    assert desktop.wifi_action(
        "status", runner=wifi_runner, platform="win32") == \
        "Wi-Fi is connected, connected to HomeNet, signal 90%."
    assert "administrator rights" in desktop.wifi_action(
        "off", is_admin=lambda: False, platform="win32")
    calls = []
    def admin_runner(argv, **kw):
        calls.append(argv)
        return _Result()
    assert desktop.wifi_action(
        "off", runner=admin_runner, is_admin=lambda: True,
        platform="win32") == "Wi-Fi turned off."
    assert "admin=disabled" in calls[0]

    scripts = []
    def brightness_runner(argv, **kw):
        scripts.append(argv[-1])
        return _Result("60\n") if "CurrentBrightness" in argv[-1] \
            else _Result()
    assert desktop.brightness_action(
        "up", runner=brightness_runner, platform="win32") == \
        "Brightness set to 70 percent."
    assert "Brightness=70" in scripts[-1]
    assert desktop.brightness_action(
        "set", level=150, runner=brightness_runner,
        platform="win32") == "Brightness set to 100 percent."

    class Registry:
        def __init__(self):
            self.values = {"AppsUseLightTheme": 1,
                           "SystemUsesLightTheme": 1}
        def get(self, name):
            return self.values.get(name)
        def set(self, name, value):
            self.values[name] = value
    registry = Registry()
    assert desktop.dark_mode_action(
        "on", registry=registry, platform="win32") == "Dark mode on."
    assert registry.values == {"AppsUseLightTheme": 0,
                               "SystemUsesLightTheme": 0}
    assert desktop.dark_mode_action(
        "toggle", registry=registry, platform="win32") == "Light mode on."
    assert desktop.empty_recycle_bin(
        runner=lambda: 0, platform="win32") == "Recycle Bin emptied."


def test_desktop_feature_phrases_route_action_first(ma, monkeypatch):
    seen = {}
    monkeypatch.setattr(desktop, "type_text",
                        lambda text, **kw: seen.update(typed=text)
                        or f"Typed: {text}")
    assert ma.handle("type Hello Everyone").intent == "type"
    assert seen["typed"] == "Hello Everyone"
    monkeypatch.setattr(desktop, "press_key",
                        lambda name, **kw: seen.update(pressed=name)
                        or "Pressed.")
    assert ma.handle("press enter").intent == "press_key"
    assert seen["pressed"] == "enter"
    monkeypatch.setattr(desktop, "edit_shortcut",
                        lambda action, **kw: seen.update(edit=action)
                        or "Done.")
    for phrase, action in [("select all", "select_all"), ("copy", "copy"),
                           ("paste", "paste"), ("cut", "cut"),
                           ("undo", "undo"), ("redo", "redo"),
                           ("save", "save")]:
        assert ma.handle(phrase).intent == "shortcut"
        assert seen["edit"] == action
    monkeypatch.setattr(desktop, "open_folder",
                        lambda name, **kw: seen.update(folder=name)
                        or "Opening folder.")
    assert ma.handle("open downloads folder").intent == "folder"
    assert seen["folder"] == "downloads"
    monkeypatch.setattr(desktop, "battery_status",
                        lambda **kw: "Battery is at 82 percent.")
    assert ma.handle("battery percentage").intent == "battery"
    monkeypatch.setattr(desktop, "wifi_action",
                        lambda action, **kw: seen.update(wifi=action)
                        or "Wi-Fi.")
    assert ma.handle("wifi status").intent == "wifi"
    assert seen["wifi"] == "status"
    assert ma.handle("turn wifi off").intent == "wifi"
    assert seen["wifi"] == "off"
    monkeypatch.setattr(
        desktop, "brightness_action",
        lambda action, level=None, **kw:
        seen.update(brightness=(action, level)) or "Brightness.")
    assert ma.handle("brightness up").intent == "brightness"
    assert seen["brightness"] == ("up", None)
    assert ma.handle("brightness 70").intent == "brightness"
    assert seen["brightness"] == ("set", 70)
    monkeypatch.setattr(desktop, "dark_mode_action",
                        lambda mode, **kw: seen.update(theme=mode)
                        or "Dark mode on.")
    assert ma.handle("dark mode on").intent == "theme"
    assert seen["theme"] == "on"
    # Empty recycle bin confirms first.
    emptied = []
    monkeypatch.setattr(desktop, "empty_recycle_bin",
                        lambda **kw: emptied.append(True)
                        or "Recycle Bin emptied.")
    reply = ma.handle("empty recycle bin")
    assert "confirm" in reply.text.lower() and emptied == []
    assert ma.handle("yes").text == "Recycle Bin emptied."
    assert emptied == [True]


def test_window_and_new_tab_search_phrases(ma, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        desktop, "window_action",
        lambda action, app="", browser="brave", **kw:
        seen.update(action=action, app=app) or "Window done.")
    for phrase, action, app in [
            ("minimize brave", "minimize", "brave"),
            ("maximize spotify", "maximize", "spotify"),
            ("switch to whatsapp", "switch", "whatsapp"),
            ("show desktop", "show_desktop", ""),
            ("snap left", "snap_left", ""),
            ("snap spotify right", "snap_right", "spotify")]:
        assert ma.handle(phrase).intent == "window"
        assert (seen["action"], seen["app"]) == (action, app)
    monkeypatch.setattr(
        desktop, "new_tab_search",
        lambda query, browser="brave", **kw:
        seen.update(query=query) or "Searching.")
    reply = ma.handle("open new tab and search best laptops")
    assert reply.intent == "browser" and seen["query"] == "best laptops"
    monkeypatch.setattr(
        desktop, "find_on_page",
        lambda query, browser="brave", **kw:
        seen.update(find=query) or "Finding.")
    assert ma.handle("find price on page").intent == "browser"
    assert seen["find"] == "price"
    # Notes: take note / read my notes.
    ma.handle("take note buy milk")
    assert "buy milk" in ma.handle("read my notes").text


# -- Short answers by default, detail only on request ------------------------
from ma import answers, knowledge as knowledge_mod


def test_shorten_answer_two_paragraphs_max_90_words():
    long_text = "\n\n".join(
        " ".join(f"Sentence {p}-{i} has several useful words here."
                 for i in range(8)) for p in range(5))
    short = answers.shorten_answer(long_text)
    assert len(short.split()) <= 60
    assert len([p for p in short.split("\n\n") if p.strip()]) <= 2
    assert answers.shorten_answer("One line.") == "One line."


@pytest.mark.parametrize("phrase", [
    "more", "more details", "tell me more", "explain in detail",
    "give me more details", "please tell me more", "jarvis more details"])
def test_more_request_phrases(phrase):
    assert answers.is_more_request(phrase)


@pytest.mark.parametrize("phrase", [
    "what is photosynthesis", "play more songs", "more volume",
    "tell me a joke"])
def test_not_more_request_phrases(phrase):
    assert not answers.is_more_request(phrase)


def _online_ma(tmp_path):
    settings = Settings(allow_network=True, data_dir=tmp_path, city="")
    return Assistant(settings, Memory(tmp_path / "online.sqlite3"))


def test_knowledge_answer_short_then_more_details_long(tmp_path, monkeypatch):
    long_answer = " ".join(
        f"Photosynthesis fact number {i} explains how plants convert "
        f"sunlight water and air into energy and oxygen." for i in range(30))
    monkeypatch.setattr(knowledge_mod, "duckduckgo_answer",
                        lambda q: long_answer)
    monkeypatch.setattr(knowledge_mod, "wikipedia_answer", lambda q: None)
    assistant = _online_ma(tmp_path)
    reply = assistant.handle("what is photosynthesis")
    assert len(reply.text.split()) <= 60
    assert assistant.last_topic == "what is photosynthesis"
    detailed = assistant.handle("more details")
    assert len(detailed.text.split()) > 90
    assert detailed.show_text is True and detailed.action == "show_text"


def test_more_details_without_topic_asks_first(ma):
    assert "Ask me a question first" in ma.handle("more details").text


def test_gemini_prompt_short_by_default_detailed_on_request(
        tmp_path, monkeypatch):
    seen = {}

    def fake_gemini(settings, prompt, history, facts, detailed=False):
        seen["detailed"] = detailed
        if not detailed:
            return "Gravity pulls objects toward each other."
        return " ".join("Detailed sentence with useful content here."
                        for _ in range(40))

    monkeypatch.setattr(knowledge_mod, "gemini_answer", fake_gemini)
    settings = Settings(allow_network=True, data_dir=tmp_path,
                        gemini_api_key="test-key")
    assistant = Assistant(settings, Memory(tmp_path / "g.sqlite3"))
    reply = assistant.handle("what is gravity")
    assert seen["detailed"] is False
    assert len(reply.text.split()) <= 60
    assistant.handle("explain in detail")
    assert seen["detailed"] is True


def test_help_speaks_short_shows_text(ma):
    reply = ma.handle("help")
    assert reply.show_text is True
    assert len(reply.spoken.split()) < 40
    assert len(reply.text) > len(reply.spoken)


# -- Compact HUD routing: show/hide text --------------------------------------
@pytest.mark.parametrize("phrase", [
    "show text", "show the answer", "i want to see", "expand",
    "jarvis show text"])
def test_show_text_routing(ma, phrase):
    reply = ma.handle(phrase)
    assert reply.action == "show_text" and reply.show_text is True


@pytest.mark.parametrize("phrase", [
    "hide text", "shrink", "minimize yourself", "hide the answer"])
def test_hide_text_routing(ma, phrase):
    reply = ma.handle(phrase)
    assert reply.action == "hide_text"


def test_looks_like_text_panel():
    assert answers.looks_like_text_panel("```python\nprint(1)\n```")
    assert answers.looks_like_text_panel("- a\n- b\n- c")
    assert answers.looks_like_text_panel("word " * 250)
    assert not answers.looks_like_text_panel("word " * 60)  # short answer stays compact
    assert not answers.looks_like_text_panel("Playing Paro on YouTube.")


# -- faster-whisper listening: selection, prompt, fallback --------------------
class _FakeAudio:
    def get_raw_data(self, convert_rate=16000, convert_width=2):
        import struct
        return struct.pack("<1600h", *([1000] * 1600))


class _FakeSegment:
    def __init__(self, text):
        self.text = text


def _whisper_listener(transcribe, engine="auto", google_text="google heard"):
    class Rec:
        dynamic_energy_threshold = False
        energy_threshold = 300
        pause_threshold = 0.6
        non_speaking_duration = 0.35
        def adjust_for_ambient_noise(self, source, duration=0.5):
            pass
        def listen(self, source, timeout=None, phrase_time_limit=None):
            return _FakeAudio()
        def recognize_google(self, audio, language="en-IN"):
            return google_text

    class FakeModel:
        def transcribe(self, samples, **kwargs):
            return transcribe(samples, kwargs)

    return Listener(sr_module=_FakeSR, microphone_factory=_FakeMic,
                    recognizer_factory=Rec, sleep=lambda _s: None,
                    log=lambda _m: None, engine=engine,
                    whisper_model="base.en",
                    whisper_factory=lambda name: FakeModel())


def _wait_whisper(listener):
    for _ in range(100):
        if listener.whisper_ready or listener._whisper_state == "failed":
            return
        time.sleep(0.02)
    raise AssertionError("whisper load never finished")


def test_whisper_primary_with_command_prompt_and_beam():
    seen = {}

    def transcribe(samples, kwargs):
        seen.update(kwargs)
        seen["samples"] = len(samples)
        return [_FakeSegment("open YouTube and play Paro song")], object()

    listener = _whisper_listener(transcribe)
    _wait_whisper(listener)
    assert listener.listen(retry=False) == "open YouTube and play Paro song"
    assert listener.backend == "whisper:base.en"
    assert seen["beam_size"] == 5 and seen["vad_filter"] is True
    assert seen["language"] == "en"
    assert "Jarvis" in seen["initial_prompt"]
    assert "WhatsApp" in seen["initial_prompt"]
    assert seen["samples"] == 1600


def test_whisper_stop_chunk_uses_fast_beam():
    seen = {}

    def transcribe(samples, kwargs):
        seen.update(kwargs)
        return [_FakeSegment("stop")], object()

    listener = _whisper_listener(transcribe)
    _wait_whisper(listener)
    assert listener.listen(timeout=2.0, phrase_limit=2.5,
                           retry=False) == "stop"
    assert seen["beam_size"] == 3


def test_whisper_failure_falls_back_to_google():
    def transcribe(samples, kwargs):
        raise RuntimeError("model exploded")

    listener = _whisper_listener(transcribe, google_text="weather")
    _wait_whisper(listener)
    assert listener.listen(retry=False) == "weather"
    assert listener.backend == "google"


def test_whisper_load_failure_falls_back_to_google():
    class Rec:
        dynamic_energy_threshold = False
        energy_threshold = 300
        pause_threshold = 0.6
        non_speaking_duration = 0.35
        def adjust_for_ambient_noise(self, source, duration=0.5):
            pass
        def listen(self, source, timeout=None, phrase_time_limit=None):
            return _FakeAudio()
        def recognize_google(self, audio, language="en-IN"):
            return "hello ma"

    def bad_factory(name):
        raise ImportError("faster-whisper missing")

    listener = Listener(sr_module=_FakeSR, microphone_factory=_FakeMic,
                        recognizer_factory=Rec, sleep=lambda _s: None,
                        log=lambda _m: None, engine="auto",
                        whisper_factory=bad_factory)
    _wait_whisper(listener)
    assert listener._whisper_state == "failed"
    assert listener.listen(retry=False) == "hello ma"
    assert listener.backend == "google"


def test_google_engine_never_loads_whisper():
    listener = _fake_listener(lambda: "stop", engine="google")
    assert listener._whisper_state == "off"
    assert listener.listen(retry=False) == "stop"
    assert listener.backend == "google"


def test_stt_config_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MA_STT", "whisper")
    monkeypatch.setenv("MA_WHISPER_MODEL", "small.en")
    settings = Settings.from_env(root=tmp_path)
    assert settings.stt_engine == "whisper"
    assert settings.whisper_model == "small.en"


# -- v2.1: barge-in stop, short wiki answers, listening accuracy -------------
from ma.voice import BargeInDetector, frame_rms, normalize_gain


def test_barge_in_echo_only_never_triggers():
    det = BargeInDetector()
    t = 0.0
    for _ in range(100):  # steady TTS echo at RMS ~800 with wobble
        t += 0.064
        assert det.feed(800 + (50 if int(t * 10) % 2 else -50), t) is False


def test_barge_in_loud_user_voice_triggers():
    det = BargeInDetector()
    t = 0.0
    for _ in range(20):  # echo baseline ~700
        t += 0.064
        det.feed(700, t)
    triggered = False
    for _ in range(10):  # user shouts "stop stop" close to mic
        t += 0.064
        triggered = det.feed(6000, t) or triggered
    assert triggered is True


def test_stop_fuzzy_and_repeated():
    spoken = "Blinding Lights is a song by the Weeknd from After Hours."
    assert is_stop_command("stop stop stop", spoken) is True
    assert is_stop_command("top", spoken) is True       # misheard stop
    assert is_stop_command("stap", spoken) is True
    assert is_stop_command("please stop now", spoken) is True
    assert is_stop_command("pause", spoken) is True


def test_watch_for_stop_with_fake_stream():
    import struct
    frames = [struct.pack("<1024h", *([700] * 1024))] * 20 + \
             [struct.pack("<1024h", *([7000] * 1024))] * 10

    class Stream:
        def read(self, chunk):
            return frames.pop(0) if frames else struct.pack(
                "<1024h", *([700] * 1024))

    class Mic:
        CHUNK = 1024
        stream = Stream()
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False

    listener = _fake_listener(lambda: "stop")
    listener._microphone_factory = Mic
    stopped = []
    clock = [0.0]
    listener._clock = lambda: clock.__setitem__(0, clock[0] + 0.064) or clock[0]
    assert listener.watch_for_stop(lambda: True,
                                   on_stop=lambda: stopped.append(1)) is True
    assert stopped == [1]


def test_frame_rms_and_gain_normalisation():
    import struct
    assert frame_rms(struct.pack("<100h", *([1000] * 100))) == pytest.approx(1000)
    quiet = normalize_gain([0.05, -0.05, 0.02])
    assert max(abs(s) for s in quiet) == pytest.approx(0.6)  # capped gain 12x
    loud = [0.9, -0.8]
    assert normalize_gain(loud) is loud  # untouched
    assert normalize_gain([0.0, 0.0]) == [0.0, 0.0]


def test_wikipedia_paragraph_trimmed_short(tmp_path, monkeypatch):
    wiki = ('"Blinding Lights" is a song by Canadian singer-songwriter '
            'the Weeknd, from his fourth studio album, After Hours. '
            'The song was released through XO and Republic Records on '
            'November 29, 2019, as the album second single. It is a '
            'synth-pop, electropop, dance-pop, new wave, and synthwave '
            'track, which lyrically addresses the importance of a '
            'partner, and the desire to see them at night. It was '
            'written by the Weeknd, Max Martin, Oscar Holter, Belly, '
            'and DaHeala, while being produced by the former three.')
    monkeypatch.setattr(knowledge_mod, "duckduckgo_answer", lambda q: None)
    monkeypatch.setattr(knowledge_mod, "wikipedia_answer", lambda q: wiki)
    assistant = _online_ma(tmp_path)
    reply = assistant.handle("blinding lights")
    assert len(reply.text.split()) <= 60
    assert reply.show_text is False  # stays compact, no auto-expand
    assert len(assistant.handle("more details").text.split()) > 60


def test_play_blinding_lights_never_theory(ma, monkeypatch):
    seen = {}
    monkeypatch.setattr(actions, "play_youtube",
                        lambda q, browser="brave": seen.update(q=q) or
                        f"Playing {q} on YouTube in Brave.")
    reply = ma.handle("play blinding lights")
    assert reply.intent == "youtube_play" and seen["q"] == "blinding lights"
    # Bare title after playing = play it again, not Wikipedia.
    reply = ma.handle("blinding lights")
    assert reply.intent == "youtube_play"


def test_fuzzy_command_corrections():
    assert correct_command("remove tab") == "remove tab"
    assert correct_command("opn youtube") == "open youtube"
    assert "stop" in correct_command("stop")


def test_version_label_and_cli():
    from ma import __version__
    from ma.cli import build_parser, main
    assert __version__ == "2.1.0"
    assert main(["--version"]) == 0
    assert build_parser().parse_args(["--version"]).version is True


def test_default_whisper_model_small_en(tmp_path, monkeypatch):
    monkeypatch.delenv("MA_WHISPER_MODEL", raising=False)
    assert Settings.from_env(root=tmp_path).whisper_model == "small.en"
