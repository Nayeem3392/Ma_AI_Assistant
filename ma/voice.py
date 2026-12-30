"""Voice I/O that never freezes the UI — and never fails silently.

Speaker: queued, sentence-chunked, interruptible TTS on its own thread with
a fallback chain, tried in order until one actually speaks:

1. pyttsx3 (COM-initialised in its thread on Windows — without that the
   engine dies silently in a worker thread, which is exactly the bug that
   made Ma inaudible),
2. direct Windows SAPI via win32com,
3. PowerShell System.Speech.Synthesis (built into Windows, no pip deps).

Every failure is logged and exposed via ``Speaker.status`` / ``.error`` so
the HUD/CLI can show "Voice: on (SAPI)" or "Voice: OFF — ..." instead of
dropping speech on the floor. ``say()`` queues even before the engine is
ready, so an early greeting is never lost.

Listener: SpeechRecognition with cached ambient calibration, dynamic energy
threshold, en-IN by default, one automatic re-ask on a miss.
Both optional — text mode always works. Install: requirements-voice.txt
Diagnose with: python -m ma --voice-test   (or --doctor)
"""
from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")

INSTALL_HINT = "pip install -r requirements-windows.txt"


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


def sapi_rate(words_per_minute: int) -> int:
    """Map wpm to the SAPI / System.Speech rate scale (-10..10, 0 = ~175)."""
    return max(-10, min(10, round((words_per_minute - 175) / 25)))


class BackendUnavailable(Exception):
    """A TTS backend cannot run here; the message says why, in plain words."""


def _com_initialize() -> bool:
    """Initialise COM on this thread (Windows). Required before touching
    SAPI/pyttsx3 from a worker thread — skipping it fails silently."""
    if sys.platform != "win32":
        return False
    try:
        import pythoncom
        pythoncom.CoInitialize()
        return True
    except Exception:
        return False


def _com_uninitialize(done: bool) -> None:
    if not done:
        return
    try:
        import pythoncom
        pythoncom.CoUninitialize()
    except Exception:
        pass


# --------------------------------------------------------------------------
# TTS backends. Each: probe() -> (ok, reason); prepare() may raise;
# speak(chunk, interrupt_event) blocks until spoken or interrupted;
# interrupt() stops current speech from another thread; close().
# --------------------------------------------------------------------------

class _Pyttsx3Backend:
    name, label = "pyttsx3", "pyttsx3"

    def __init__(self, rate: int = 175, voice: str = ""):
        self.rate, self.voice = rate, voice
        self._engine = None
        self._com = False

    @staticmethod
    def probe() -> tuple[bool, str]:
        try:
            import pyttsx3  # noqa: F401
            return True, "pyttsx3 installed"
        except ImportError:
            return False, f"pyttsx3 not installed ({INSTALL_HINT})"

    def prepare(self) -> None:
        if self._engine is not None:
            return
        ok, reason = self.probe()
        if not ok:
            raise BackendUnavailable(reason)
        import pyttsx3
        self._com = _com_initialize()
        try:
            engine = pyttsx3.init()  # SAPI5 on Windows
        except Exception as exc:
            _com_uninitialize(self._com)
            self._com = False
            raise BackendUnavailable(f"pyttsx3 engine failed to start: {exc}") from exc
        try:
            best = pick_voice(engine.getProperty("voices"), self.voice)
            if best:
                engine.setProperty("voice", best.id)
        except Exception:
            pass  # voice choice is cosmetic; speaking is not
        engine.setProperty("rate", self.rate)      # clear, not rushed
        engine.setProperty("volume", 1.0)          # normalised full volume
        self._engine = engine

    def speak(self, chunk: str, interrupt: threading.Event) -> None:
        self.prepare()
        self._engine.say(chunk)
        self._engine.runAndWait()
        if interrupt.is_set():
            # A stopped pyttsx3 engine often refuses to speak again;
            # force a fresh engine next time.
            self._engine = None

    def interrupt(self) -> None:
        engine = self._engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass

    def close(self) -> None:
        self._engine = None
        _com_uninitialize(self._com)
        self._com = False


class _SapiBackend:
    """Direct Windows SAPI (SAPI.SpVoice) via pywin32."""

    name, label = "sapi", "SAPI"

    def __init__(self, rate: int = 175, voice: str = ""):
        self.rate, self.voice = rate, voice
        self._voice = None
        self._com = False

    @staticmethod
    def probe() -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "SAPI is Windows-only"
        try:
            import win32com.client  # noqa: F401
            return True, "pywin32 installed"
        except ImportError:
            return False, f"pywin32 not installed ({INSTALL_HINT})"

    def prepare(self) -> None:
        if self._voice is not None:
            return
        ok, reason = self.probe()
        if not ok:
            raise BackendUnavailable(reason)
        import win32com.client
        self._com = _com_initialize()
        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
        except Exception as exc:
            _com_uninitialize(self._com)
            self._com = False
            raise BackendUnavailable(f"SAPI failed to start: {exc}") from exc
        voice.Rate = sapi_rate(self.rate)
        voice.Volume = 100
        try:
            tokens = list(voice.GetVoices())
            wrappers = []
            for token in tokens:
                description = token.GetDescription()
                wrappers.append(type("V", (), {
                    "name": description, "languages": [], "id": token})())
            best = pick_voice(wrappers, self.voice)
            if best is not None:
                voice.Voice = best.id
        except Exception:
            pass
        self._voice = voice

    def speak(self, chunk: str, interrupt: threading.Event) -> None:
        self.prepare()
        # SVSFlagsAsync=1 so we can poll for barge-in; purge=2 stops speech.
        self._voice.Speak(chunk, 1)
        while not self._voice.WaitUntilDone(80):
            if interrupt.is_set():
                self.interrupt()
                return

    def interrupt(self) -> None:
        voice = self._voice
        if voice is not None:
            try:
                voice.Speak("", 3)  # async + purge-before-speak = stop now
            except Exception:
                pass

    def close(self) -> None:
        self._voice = None
        _com_uninitialize(self._com)
        self._com = False


_PS_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "$s.Rate = {rate}; $s.Volume = 100; "
    "$pref = $env:MA_TTS_VOICE_PREF; "
    "if ($pref) {{ foreach ($v in $s.GetInstalledVoices()) {{ "
    "if ($v.VoiceInfo.Name -like \"*$pref*\") "
    "{{ $s.SelectVoice($v.VoiceInfo.Name); break }} }} }}; "
    "$text = [Console]::In.ReadToEnd(); "
    "if ($text) {{ $s.Speak($text) }}"
)


def powershell_command(rate: int = 175) -> list[str] | None:
    """Command for the no-dependency Windows TTS fallback. The text itself
    travels over stdin, never inside the command line (no quoting bugs,
    no injection)."""
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return None
    return [exe, "-NoProfile", "-NonInteractive", "-Command",
            _PS_SCRIPT.format(rate=sapi_rate(rate))]


class _PowerShellBackend:
    """System.Speech.Synthesis via PowerShell — built into Windows."""

    name, label = "powershell", "PowerShell speech"

    def __init__(self, rate: int = 175, voice: str = ""):
        self.rate, self.voice = rate, voice
        self._proc: subprocess.Popen | None = None

    @staticmethod
    def probe() -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "PowerShell speech is Windows-only"
        if powershell_command() is None:
            return False, "powershell.exe not found on PATH"
        return True, "powershell.exe found (no extra installs needed)"

    def prepare(self) -> None:
        ok, reason = self.probe()
        if not ok:
            raise BackendUnavailable(reason)

    def speak(self, chunk: str, interrupt: threading.Event) -> None:
        self.prepare()
        env = dict(os.environ)
        if self.voice:
            env["MA_TTS_VOICE_PREF"] = self.voice
        proc = subprocess.Popen(
            powershell_command(self.rate), stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        self._proc = proc
        try:
            _, stderr = proc.communicate(chunk.encode("utf-8"), timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise BackendUnavailable("PowerShell speech timed out") from None
        finally:
            self._proc = None
        if interrupt.is_set():
            return  # we killed it on purpose (barge-in)
        if proc.returncode != 0:
            detail = (stderr or b"").decode("utf-8", "replace").strip()
            raise BackendUnavailable(
                f"PowerShell speech failed: {detail[:200] or proc.returncode}")

    def interrupt(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

    def close(self) -> None:
        self.interrupt()


_BACKEND_CLASSES = (_Pyttsx3Backend, _SapiBackend, _PowerShellBackend)


def default_backend_factories():
    """[(name, label, factory(rate, voice) -> backend)] in fallback order."""
    return [(cls.name, cls.label,
             (lambda c: lambda rate, voice: c(rate, voice))(cls))
            for cls in _BACKEND_CLASSES]


def backend_report(factories=None) -> list[dict]:
    """Availability of every TTS backend, without speaking."""
    report = []
    probes = {cls.name: cls.probe for cls in _BACKEND_CLASSES}
    for name, label, _factory in factories or default_backend_factories():
        probe = probes.get(name)
        if probe is None:
            report.append({"name": name, "label": label,
                           "available": True, "reason": "custom backend"})
            continue
        ok, reason = probe()
        report.append({"name": name, "label": label,
                       "available": ok, "reason": reason})
    return report


def run_voice_test(phrase: str, rate: int = 175, voice: str = "",
                   factories=None, out=print) -> int:
    """Speak `phrase` via the first backend that works; report each one.

    Returns 0 if some backend spoke, 1 if none could.
    """
    factories = factories or default_backend_factories()
    interrupt = threading.Event()
    spoke = False
    for name, label, factory in factories:
        if spoke:
            out(f"  {label:<18} SKIP  (earlier backend already works)")
            continue
        try:
            backend = factory(rate, voice)
            backend.prepare()
            backend.speak(phrase, interrupt)
            backend.close()
        except Exception as exc:
            out(f"  {label:<18} FAIL  {exc}")
            continue
        out(f"  {label:<18} PASS  (you should have heard Ma just now)")
        spoke = True
    if spoke:
        out("Voice test PASSED.")
        return 0
    out("Voice test FAILED — no TTS backend could speak.")
    out(f"Fix: {INSTALL_HINT}  (then run this test again)")
    out("Also check Windows Settings > System > Sound: output device and volume.")
    return 1


def doctor_lines(settings, factories=None) -> list[str]:
    """Human-readable health check. Never prints secret values."""
    lines = [f"Platform: {sys.platform} · Python {sys.version.split()[0]}",
             f"Voice output setting: "
             f"{'enabled' if settings.voice_enabled else 'DISABLED (MA_VOICE=0)'}"]
    for entry in backend_report(factories):
        mark = "ok " if entry["available"] else "MISSING"
        lines.append(f"TTS {entry['label']:<18} {mark}  {entry['reason']}")
    try:
        import speech_recognition as sr
        try:
            mics = sr.Microphone.list_microphone_names()
            lines.append(f"Microphone: ok ({len(mics)} device(s) found)")
        except Exception as exc:
            lines.append(f"Microphone: PROBLEM ({exc}) — check PyAudio / mic permission")
        lines.append(f"Speech recognition: ok (language {settings.stt_language})")
    except ImportError:
        lines.append("Microphone / speech recognition: MISSING "
                     "(pip install -r requirements-voice.txt)")
    lines.append("Gemini key: present" if settings.gemini_api_key
                 else "Gemini key: not set (optional; web fallback still works)")
    lines.append(f"Network: {'allowed' if settings.allow_network else 'offline mode'}")
    return lines


class Speaker:
    """Queued TTS with a fallback chain and a visible status.

    ``status`` is always human-readable ("Voice: on (SAPI)",
    "Voice: OFF — ..."); ``error`` holds the last failure reason.
    ``on_status(status)`` and ``on_speaking(bool)`` callbacks fire from
    the worker thread — UIs should forward them through a queue.
    """

    def __init__(self, enabled: bool = True, rate: int = 175, voice: str = "",
                 backend_factories=None, log=None):
        self.enabled = enabled
        self.rate = rate
        self.voice = voice
        self._factories = backend_factories or default_backend_factories()
        self._log = log or (lambda msg: print(msg, flush=True))
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._backend = None
        self._backend_index = 0
        self._interrupt = threading.Event()
        self._stopped = False
        self._dead = False
        self._pending = 0
        self._idle = threading.Condition()
        self.is_speaking = False
        self.backend_name: str | None = None
        self.error: str | None = None
        self.on_speaking = None  # callable(bool)
        self.on_status = None    # callable(str)
        self.status = ("Voice: starting…" if enabled
                       else "Voice: OFF (disabled in settings)")

    @property
    def available(self) -> bool:
        """True once a backend has actually spoken (or is ready to)."""
        return self.enabled and not self._dead and self.backend_name is not None

    # -- status ------------------------------------------------------------
    def _set_status(self, status: str, error: str | None = None) -> None:
        changed = status != self.status
        self.status = status
        if error is not None:
            self.error = error
        if changed:
            self._log(f"[Ma voice] {status}")
            if self.on_status:
                try:
                    self.on_status(status)
                except Exception:
                    pass

    # -- lifecycle -----------------------------------------------------------
    def start(self) -> bool:
        """Start (or retry after a total failure) the TTS worker thread."""
        if not self.enabled:
            self._set_status("Voice: OFF (disabled in settings)")
            return False
        self._stopped = False
        if self._thread and self._thread.is_alive():
            return True
        # Fresh attempt: re-walk the whole fallback chain.
        self._dead = False
        self._backend = None
        self._backend_index = 0
        self.backend_name = None
        self._set_status("Voice: starting…")
        self._thread = threading.Thread(target=self._run, name="ma-tts",
                                        daemon=True)
        self._thread.start()
        return True

    def say(self, text: str) -> bool:
        """Queue speech. Works before the engine is ready — the greeting
        waits in the queue instead of being dropped. Returns False (and
        says why, via status/log) only if voice is off or fully broken."""
        if not text or not text.strip():
            return False
        if not self.enabled:
            self._set_status("Voice: OFF (disabled in settings)")
            return False
        if self._dead:
            self._log(f"[Ma voice] cannot speak, voice is off: {self.error}")
            return False
        if not (self._thread and self._thread.is_alive()) and not self._stopped:
            self.start()
        with self._idle:
            self._pending += 1
        self._queue.put(text[:1200])
        return True

    def interrupt(self) -> None:
        """Stop current speech and drop anything queued (barge-in)."""
        self._interrupt.set()
        drained = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                drained += 1
        if drained:
            with self._idle:
                self._pending = max(0, self._pending - drained)
                self._idle.notify_all()
        backend = self._backend
        if backend is not None:
            try:
                backend.interrupt()
            except Exception:
                pass

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Block until queued speech finishes (CLI one-shot / shutdown)."""
        deadline = None if timeout is None else time.time() + timeout
        with self._idle:
            while self._pending > 0:
                remaining = None if deadline is None else deadline - time.time()
                if remaining is not None and remaining <= 0:
                    return False
                self._idle.wait(remaining)
            return True

    def stop(self) -> None:
        self._stopped = True
        self.interrupt()
        self._queue.put(None)

    # -- worker ---------------------------------------------------------------
    def _next_backend(self):
        """Create the next backend in the chain, or None when exhausted."""
        while self._backend_index < len(self._factories):
            name, label, factory = self._factories[self._backend_index]
            self._backend_index += 1
            try:
                backend = factory(self.rate, self.voice)
                backend.prepare()
            except Exception as exc:
                self._log(f"[Ma voice] {label} unavailable: {exc}")
                self.error = f"{label}: {exc}"
                continue
            backend.name = getattr(backend, "name", name)
            backend.label = getattr(backend, "label", label)
            return backend
        return None

    def _speak_chunk(self, chunk: str) -> bool:
        """Speak one chunk, falling through backends on failure."""
        while True:
            if self._backend is None:
                self._backend = self._next_backend()
                if self._backend is None:
                    return False
                self.backend_name = self._backend.name
                self._set_status(f"Voice: on ({self._backend.label})")
            try:
                self._backend.speak(chunk, self._interrupt)
                return True
            except Exception as exc:
                label = self._backend.label
                self._log(f"[Ma voice] {label} failed while speaking: {exc}")
                self.error = f"{label}: {exc}"
                try:
                    self._backend.close()
                except Exception:
                    pass
                self._backend = None
                self.backend_name = None
                if self._interrupt.is_set():
                    return True  # user barged in; not a backend failure

    def _fail_all(self) -> None:
        self._dead = True
        reason = self.error or "no TTS backend available"
        self._set_status(
            f"Voice: OFF — could not start speech ({reason}). "
            f"Run: {INSTALL_HINT}, then: python -m ma --voice-test",
            error=reason)
        # Drop queued speech instead of holding it forever.
        drained = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                drained += 1
        if drained:
            with self._idle:
                self._pending = max(0, self._pending - drained)
                self._idle.notify_all()

    def _run(self) -> None:
        try:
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
                        if not self._speak_chunk(chunk):
                            self._fail_all()
                            return
                finally:
                    self.is_speaking = False
                    if self.on_speaking:
                        self.on_speaking(False)
                    with self._idle:
                        self._pending = max(0, self._pending - 1)
                        self._idle.notify_all()
        finally:
            if self._backend is not None:
                try:
                    self._backend.close()
                except Exception:
                    pass
                self._backend = None


class Listener:
    """Speech recognition with cached calibration (not re-done every listen)."""

    CALIBRATION_TTL = 120.0  # seconds

    def __init__(self, language: str = "en-IN"):
        self.language = language or "en-IN"
        self.available = False
        self.error: str | None = None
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
        except ImportError as exc:
            self._sr = None
            self.error = f"SpeechRecognition not installed ({exc})"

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
