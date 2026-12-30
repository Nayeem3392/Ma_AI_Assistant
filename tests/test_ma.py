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
