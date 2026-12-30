"""Command line: python -m ma --text | --voice | --hud | --voice-test | --doctor."""
from __future__ import annotations

import argparse
import sys
import time

from . import __version__
from .brain import Assistant
from .presence import PresenceController
from .config import Settings
from .voice import (Listener, Speaker, VoiceLoopSupervisor, doctor_lines,
                    is_stop_command, run_voice_test)

BANNER = f"""
╔══════════════════════════════════════╗
║   MA v{__version__} · your personal AI assistant  ║
║  call "Ma"/"Jarvis" · "sleep" hides  ║
╚══════════════════════════════════════╝"""


def run_text(assistant: Assistant, speaker: Speaker) -> int:
    print(BANNER)
    assistant.on_reminder = lambda msg: (print(f"\n⏰ {msg}"), speaker.say(msg))
    assistant.start_scheduler()
    while True:
        try:
            raw = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            return 0
        if not raw:
            continue
        if raw.lower().strip(" .!") in ("stop", "stop talking", "quiet",
                                         "enough", "shut up"):
            speaker.interrupt()
            print("Ma: Stopped.")
            continue
        reply = assistant.handle(raw)
        print(f"Ma: {reply.text}")
        if reply.action == "stop_speaking":
            speaker.interrupt()
        else:
            speaker.say(reply.spoken)
        if reply.exit:
            speaker.wait_idle(timeout=15)
            return 0


def run_voice(assistant: Assistant, speaker: Speaker) -> int:
    listener = Listener(language=assistant.settings.stt_language,
                     engine=getattr(assistant.settings, 'stt_engine', 'auto'),
                     whisper_model=getattr(assistant.settings, 'whisper_model', 'small.en'))
    if not listener.available:
        print("Voice input needs: pip install -r requirements-voice.txt")
        print("Falling back to text mode.\n")
        return run_text(assistant, speaker)
    print(BANNER)
    print('Asleep. Say "Ma" or "Jarvis" to wake me, then your command.')
    print('Say "sleep" to hide me, "shutdown assistant" to close. Ctrl+C stops.')
    print("Listening… (watchdog restarts listening automatically if it hangs)")
    assistant.on_reminder = lambda msg: (print(f"\n⏰ {msg}"), speaker.say(msg))
    assistant.start_scheduler()
    presence = PresenceController(awake=False)
    done = {"exit": False}

    def step(beat) -> bool:
        beat()
        if speaker.is_speaking:
            # Continuous barge-in: mic stays open, loud "stop" cuts in.
            if listener.watch_for_stop(
                    lambda: speaker.is_speaking,
                    on_stop=speaker.interrupt, beat=beat):
                print("\nHeard: stop\nMa: Stopped.")
            return True
        heard = listener.listen(timeout=4.0, phrase_limit=16.0, retry=False)
        beat()
        if not heard:
            return True
        decision = presence.feed(heard, source="voice")
        if decision.action == "ignore":
            return True
        print(f"\nHeard: {heard}")
        if decision.action == "exit":
            print("Ma: Shutting down. Goodbye.")
            speaker.say("Shutting down. Goodbye.")
            speaker.wait_idle(timeout=15)
            done["exit"] = True
            return False
        if decision.action == "hide":
            print("Ma: Going to sleep. Call Ma or Jarvis when you need me.")
            speaker.say("Going to sleep.")
            return True
        if decision.action == "summon" and not decision.command:
            print("Ma: Yes? I am listening.")
            speaker.say("Yes? I am listening.")
            return True
        command = decision.command or heard
        reply = assistant.handle(command)
        print(f"Ma: {reply.text}")
        if reply.action == "stop_speaking":
            speaker.interrupt()
        else:
            speaker.say(reply.spoken)
        if reply.action == "hide":
            presence.sleep()
        if reply.exit:
            speaker.wait_idle(timeout=15)
            done["exit"] = True
            return False
        return True

    supervisor = VoiceLoopSupervisor(
        step, status_callback=lambda status: print(f"[{status}]"),
        heartbeat_timeout=25.0)
    supervisor.start()
    try:
        while not done["exit"]:
            time.sleep(0.25)
    except KeyboardInterrupt:
        print("\nGoodbye.")
    finally:
        supervisor.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ma", description="Ma AI Assistant")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--text", action="store_true", help="terminal chat (default)")
    mode.add_argument("--voice", action="store_true", help="microphone + speech")
    mode.add_argument("--hud", action="store_true", help="Jarvis HUD window")
    parser.add_argument("--version", action="store_true",
                        help="print Ma version and exit")
    mode.add_argument("--voice-test", action="store_true",
                      help="test every speech backend out loud and report PASS/FAIL")
    mode.add_argument("--doctor", action="store_true",
                      help="check mic, speech, TTS backends and Gemini key, then voice-test")
    parser.add_argument("--no-voice", action="store_true", help="disable speech output")
    parser.add_argument("command", nargs="*", help="one-shot command, e.g. what time is it")
    return parser


def run_voice_test_command(settings: Settings) -> int:
    name = settings.user_name or "Nayeem"
    phrase = f"Hello {name}, I am {settings.name}. Voice test successful."
    print(f'Testing speech backends — listen for: "{phrase}"')
    return run_voice_test(phrase, rate=settings.tts_rate, voice=settings.tts_voice)


def run_doctor(settings: Settings) -> int:
    print("Ma doctor — checking voice, mic and setup:")
    for line in doctor_lines(settings):
        print(f"  {line}")
    print()
    return run_voice_test_command(settings)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.version:
        print(f"Ma AI Assistant v{__version__}")
        return 0
    print(f"Ma AI Assistant v{__version__} starting…")
    settings = Settings.from_env()
    if args.voice_test:
        return run_voice_test_command(settings)
    if args.doctor:
        return run_doctor(settings)
    assistant = Assistant(settings)
    speaker = Speaker(enabled=settings.voice_enabled and not args.no_voice,
                      rate=settings.tts_rate, voice=settings.tts_voice)
    speaker.start()
    assistant.is_speaking = lambda: speaker.is_speaking

    if args.command:
        reply = assistant.handle(" ".join(args.command))
        print(reply.text)
        if reply.action != "stop_speaking":
            speaker.say(reply.spoken)
        speaker.wait_idle(timeout=30)  # do not exit before Ma finishes speaking
        return 0
    if args.hud:
        from .hud import run_hud
        return run_hud(assistant, speaker)
    if args.voice:
        return run_voice(assistant, speaker)
    return run_text(assistant, speaker)


if __name__ == "__main__":
    sys.exit(main())
