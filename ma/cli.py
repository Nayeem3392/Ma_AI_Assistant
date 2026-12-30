"""Command line: python -m ma --text | --voice | --hud  (or one-shot command)."""
from __future__ import annotations

import argparse
import sys
import time

from .brain import Assistant
from .presence import PresenceController
from .config import Settings
from .voice import Listener, Speaker

BANNER = """
╔══════════════════════════════════════╗
║   MA  ·  your personal AI assistant  ║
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
        reply = assistant.handle(raw)
        print(f"Ma: {reply.text}")
        speaker.say(reply.text)
        if reply.exit:
            return 0


def run_voice(assistant: Assistant, speaker: Speaker) -> int:
    listener = Listener(language=assistant.settings.stt_language)
    if not listener.available:
        print("Voice input needs: pip install -r requirements-voice.txt")
        print("Falling back to text mode.\n")
        return run_text(assistant, speaker)
    print(BANNER)
    print('Asleep. Say "Ma" or "Jarvis" to wake me, then your command.')
    print('Say "sleep" to hide me, "shutdown assistant" to close. Ctrl+C stops.')
    assistant.on_reminder = lambda msg: (print(f"\n⏰ {msg}"), speaker.say(msg))
    assistant.start_scheduler()
    presence = PresenceController(awake=False)
    while True:
        try:
            if speaker.is_speaking:
                time.sleep(0.15)
                continue
            heard = listener.listen(timeout=5.0, retry=False)
        except KeyboardInterrupt:
            print("\nGoodbye.")
            return 0
        if not heard:
            continue
        decision = presence.feed(heard, source="voice")
        if decision.action == "ignore":
            continue  # asleep: only wake phrases act
        print(f"\nHeard: {heard}")
        if decision.action == "exit":
            print("Ma: Shutting down. Goodbye.")
            speaker.say("Shutting down. Goodbye.")
            return 0
        if decision.action == "hide":
            print("Ma: Going to sleep. Call Ma or Jarvis when you need me.")
            speaker.say("Going to sleep.")
            continue
        if decision.action == "summon" and not decision.command:
            print("Ma: Yes? I am listening.")
            speaker.say("Yes? I am listening.")
            continue
        command = decision.command or heard
        reply = assistant.handle(command)
        print(f"Ma: {reply.text}")
        speaker.say(reply.text)
        if reply.action == "hide":
            presence.sleep()
        if reply.exit:
            return 0

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ma", description="Ma AI Assistant")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--text", action="store_true", help="terminal chat (default)")
    mode.add_argument("--voice", action="store_true", help="microphone + speech")
    mode.add_argument("--hud", action="store_true", help="Jarvis HUD window")
    parser.add_argument("--no-voice", action="store_true", help="disable speech output")
    parser.add_argument("command", nargs="*", help="one-shot command, e.g. what time is it")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    assistant = Assistant(settings)
    speaker = Speaker(enabled=settings.voice_enabled and not args.no_voice,
                      rate=settings.tts_rate, voice=settings.tts_voice)
    speaker.start()

    if args.command:
        reply = assistant.handle(" ".join(args.command))
        print(reply.text)
        speaker.say(reply.text)
        return 0
    if args.hud:
        from .hud import run_hud
        return run_hud(assistant, speaker)
    if args.voice:
        return run_voice(assistant, speaker)
    return run_text(assistant, speaker)


if __name__ == "__main__":
    sys.exit(main())
