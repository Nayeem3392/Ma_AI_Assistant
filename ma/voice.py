"""Voice I/O that never freezes the UI.

Speaker: queued, sentence-chunked, interruptible TTS on its own thread,
best available voice picked automatically (natural/neural + English first).
Listener: SpeechRecognition with cached ambient calibration, dynamic energy
threshold, en-IN by default, one automatic re-ask on a miss.
Both optional — text mode always works. Install: requirements-voice.txt
"""
from __future__ import annotations

import queue
import re
import threading
import time

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")


def chunk_sentences(text: str, max_len: int = 220) -> list[str]:
    """Split into speakable chunks so speech starts fast and stops cleanly."""
    clean = text.replace("•", "").replace("*", "").strip()
    chunks: list[str] = []
    for sentence in _SENTENCE.findall(clean):
        sentence = " ".join(sentence.split())
        if not sentence:
            continue
        while len(sentence) > max_len:
            cut = sentence.rfind(",", 0, max_len)
            cut = cut if cut > 60 else max_len
            chunks.append(sentence[:cut].strip())
            sentence = sentence[cut:].lstrip(", ")
        if sentence:
            chunks.append(sentence)
    return chunks


def pick_voice(voices, preferred: str = ""):
    """Rank voices: explicit preference > natural/neural > en-IN > en-GB > en."""
    if not voices:
        return None
    if preferred:
        for voice in voices:
            if preferred.lower() in (voice.name or "").lower():
                return voice

    def score(voice) -> int:
        name = (voice.name or "").lower()
        langs = " ".join(str(x).lower() for x in (getattr(voice, "languages", []) or []))
        points = 0
        if "natural" in name or "neural" in name:
            points += 50
        if "en-in" in langs or "india" in name or "ravi" in name or "heera" in name:
            points += 40
        elif "en-gb" in langs or "united kingdom" in name:
            points += 30
        elif "en" in langs or "english" in name or "zira" in name or "david" in name:
            points += 20
        if "desktop" in name:  # older SAPI voices sound flatter
            points -= 5
        return points

    return max(voices, key=score)


class Speaker:
    def __init__(self, enabled: bool = True, rate: int = 175, voice: str = ""):
        self.enabled = enabled
        self.rate = rate
        self.voice = voice
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._engine = None
        self._interrupt = threading.Event()
        self.available = False
        self.is_speaking = False
        self.on_speaking = None  # callable(bool)

    def start(self) -> bool:
        if not self.enabled:
            return False
        try:
            import pyttsx3  # noqa: F401  probe; engine lives in its thread
        except ImportError:
            self.available = False
            return False
        self.available = True
        if not (self._thread and self._thread.is_alive()):
            self._thread = threading.Thread(target=self._run, name="ma-tts", daemon=True)
            self._thread.start()
        return True

    def _run(self) -> None:
        import pyttsx3
        engine = pyttsx3.init()  # SAPI5 on Windows
        self._engine = engine
        try:
            best = pick_voice(engine.getProperty("voices"), self.voice)
            if best:
                engine.setProperty("voice", best.id)
        except Exception:
            pass
        engine.setProperty("rate", self.rate)      # clear, not rushed
        engine.setProperty("volume", 1.0)          # normalised full volume
        while True:
            text = self._queue.get()
            if text is None:
                break
            self._interrupt.clear()
            try:
                self.is_speaking = True
                if self.on_speaking:
                    self.on_speaking(True)
                for chunk in chunk_sentences(text):
                    if self._interrupt.is_set():
                        break
                    engine.say(chunk)
                    engine.runAndWait()
            except Exception:
                pass
            finally:
                self.is_speaking = False
                if self.on_speaking:
                    self.on_speaking(False)

    def say(self, text: str) -> None:
        if self.available and text:
            self._queue.put(text[:1200])

    def interrupt(self) -> None:
        """Stop current speech and drop anything queued (barge-in)."""
        self._interrupt.set()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        engine = self._engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass

    def stop(self) -> None:
        self.interrupt()
        self._queue.put(None)


class Listener:
    """Speech recognition with cached calibration (not re-done every listen)."""

    CALIBRATION_TTL = 120.0  # seconds

    def __init__(self, language: str = "en-IN"):
        self.language = language or "en-IN"
        self.available = False
        self._recognizer = None
        self._calibrated_at = 0.0
        try:
            import speech_recognition as sr
            self._sr = sr
            self._recognizer = sr.Recognizer()
            self._recognizer.dynamic_energy_threshold = True
            self._recognizer.energy_threshold = 300
            self._recognizer.pause_threshold = 0.7
            self._recognizer.non_speaking_duration = 0.4
            self.available = True
        except ImportError:
            self._sr = None

    def _calibrate(self, source) -> None:
        if time.time() - self._calibrated_at < self.CALIBRATION_TTL:
            return
        self._recognizer.adjust_for_ambient_noise(source, duration=0.6)
        self._calibrated_at = time.time()

    def _listen_once(self, timeout: float, phrase_limit: float) -> str | None:
        try:
            with self._sr.Microphone() as source:
                self._calibrate(source)
                audio = self._recognizer.listen(
                    source, timeout=timeout, phrase_time_limit=phrase_limit)
            text = self._recognizer.recognize_google(audio, language=self.language)
            return text.strip() or None
        except Exception:
            return None

    def listen(self, timeout: float = 6.0, phrase_limit: float = 14.0,
               retry: bool = True) -> str | None:
        """Blocking — call from a worker thread. Re-asks once on a miss."""
        if not self.available:
            return None
        text = self._listen_once(timeout, phrase_limit)
        if text is None and retry:
            # One fallback pass with fresh calibration (room may have changed).
            self._calibrated_at = 0.0
            text = self._listen_once(timeout, phrase_limit)
        return text
