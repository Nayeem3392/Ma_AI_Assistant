"""Voice I/O that never freezes the UI — and never fails silently.

Speaker: queued, sentence-chunked, interruptible TTS on its own thread with
a fallback chain, tried in order until one actually speaks:

1. direct Windows SAPI via win32com — a FRESH SpVoice per utterance,
2. pyttsx3 — a FRESH engine per utterance (reusing one engine is the
   classic "speaks the first reply, then goes silent/hangs on the second
   runAndWait()" bug, and engine.stop() from barge-in poisons a reused
   engine permanently),
3. PowerShell System.Speech.Synthesis (built into Windows, no pip deps).

Every utterance runs under a watchdog: if a backend hangs or returns
suspiciously instantly for a long chunk (silent no-op), it is interrupted,
logged, and the chunk is retried on the next backend. A failed chain does
not kill voice for the session — the next reply retries from the top.

Every failure is logged and exposed via ``Speaker.status`` / ``.error`` so
the HUD/CLI can show "Voice: on (SAPI)" or "Voice: OFF — ..." instead of
dropping speech on the floor. ``say()`` queues even before the engine is
ready, so an early greeting is never lost.

Listener: faster-whisper (CTranslate2, CPU int8, small.en by default (i7 handles int8 smoothly))
for accurate local recognition, lazy-loaded in the background so startup
is never blocked; Google SpeechRecognition is the fallback while the
model loads or if Whisper is unavailable. MA_STT=auto|whisper|google,
MA_WHISPER_MODEL=tiny.en|base.en|small.en.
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

class _SapiBackend:
    """Direct Windows SAPI (SAPI.SpVoice) via pywin32 — primary backend.

    A fresh SpVoice is created for EVERY utterance, on the thread that
    speaks it, with COM initialised/uninitialised around it. Reusing a
    voice object across utterances/threads (especially after a purge from
    barge-in) is how speech silently stops after the first reply.
    """

    name, label = "sapi", "SAPI"

    def __init__(self, rate: int = 175, voice: str = ""):
        self.rate, self.voice = rate, voice
        self._voice = None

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
        ok, reason = self.probe()
        if not ok:
            raise BackendUnavailable(reason)

    def speak(self, chunk: str, interrupt: threading.Event) -> None:
        self.prepare()
        import win32com.client
        com = _com_initialize()
        voice = None
        try:
            try:
                voice = win32com.client.Dispatch("SAPI.SpVoice")
            except Exception as exc:
                raise BackendUnavailable(f"SAPI failed to start: {exc}") from exc
            self._voice = voice
            voice.Rate = sapi_rate(self.rate)
            voice.Volume = 100
            try:
                wrappers = []
                for token in list(voice.GetVoices()):
                    wrappers.append(type("V", (), {
                        "name": token.GetDescription(),
                        "languages": [], "id": token})())
                best = pick_voice(wrappers, self.voice)
                if best is not None:
                    voice.Voice = best.id
            except Exception:
                pass  # voice choice is cosmetic; speaking is not
            # SVSFlagsAsync=1 so we can poll for barge-in on THIS thread
            # (purging a COM object from another thread is unreliable).
            voice.Speak(chunk, 1)
            while not voice.WaitUntilDone(50):
                if interrupt.is_set():
                    try:
                        voice.Speak("", 3)  # async + purge = stop now
                    except Exception:
                        pass
                    return
        finally:
            self._voice = None
            _com_uninitialize(com)

    def interrupt(self) -> None:
        # The speak loop polls the interrupt event and purges itself;
        # this cross-thread attempt is only a best-effort extra.
        voice = self._voice
        if voice is not None:
            try:
                voice.Speak("", 3)
            except Exception:
                pass

    def close(self) -> None:
        self._voice = None


class _Pyttsx3Backend:
    """pyttsx3 with a FRESH engine per utterance — never reused.

    Reusing one pyttsx3 engine is the well-known Windows failure where
    the first runAndWait() speaks and later ones hang or return silently,
    and engine.stop() (barge-in) can poison the engine for good. So:
    COM init -> init -> say -> runAndWait -> stop -> delete -> COM uninit,
    every single time.
    """

    name, label = "pyttsx3", "pyttsx3"

    def __init__(self, rate: int = 175, voice: str = ""):
        self.rate, self.voice = rate, voice
        self._engine = None

    @staticmethod
    def probe() -> tuple[bool, str]:
        try:
            import pyttsx3  # noqa: F401
            return True, "pyttsx3 installed"
        except ImportError:
            return False, f"pyttsx3 not installed ({INSTALL_HINT})"

    def prepare(self) -> None:
        ok, reason = self.probe()
        if not ok:
            raise BackendUnavailable(reason)

    def speak(self, chunk: str, interrupt: threading.Event) -> None:
        self.prepare()
        import pyttsx3
        com = _com_initialize()
        engine = None
        try:
            try:
                engine = pyttsx3.init()  # fresh engine, this utterance only
            except Exception as exc:
                raise BackendUnavailable(
                    f"pyttsx3 engine failed to start: {exc}") from exc
            self._engine = engine
            try:
                best = pick_voice(engine.getProperty("voices"), self.voice)
                if best:
                    engine.setProperty("voice", best.id)
            except Exception:
                pass  # voice choice is cosmetic; speaking is not
            engine.setProperty("rate", self.rate)      # clear, not rushed
            engine.setProperty("volume", 1.0)          # normalised full volume
            engine.say(chunk)
            engine.runAndWait()
        finally:
            self._engine = None
            if engine is not None:
                try:
                    engine.stop()
                except Exception:
                    pass
                del engine  # never reuse: next utterance builds a new one
            _com_uninitialize(com)

    def interrupt(self) -> None:
        engine = self._engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass

    def close(self) -> None:
        self._engine = None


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


_BACKEND_CLASSES = (_SapiBackend, _Pyttsx3Backend, _PowerShellBackend)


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
            # Second utterance on purpose: the classic bug is speaking
            # the first reply and then going silent.
            backend.speak("Second check. I can keep talking.", interrupt)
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
        engine = getattr(settings, "stt_engine", "auto")
        model = getattr(settings, "whisper_model", "small.en")
        try:
            import faster_whisper  # noqa: F401
            lines.append(f"Listening model: faster-whisper {model} "
                         f"(CPU int8, MA_STT={engine}; first run downloads "
                         "the model, about 150 MB for base.en)")
        except ImportError:
            lines.append("Listening model: Google fallback only "
                         "(faster-whisper missing — pip install "
                         "-r requirements-windows.txt for accurate "
                         "local listening)")
    except ImportError:
        lines.append("Microphone / speech recognition: MISSING "
                     "(pip install -r requirements-voice.txt)")
    lines.append("Gemini key: present" if settings.gemini_api_key
                 else "Gemini key: not set (optional; web fallback still works)")
    lines.append(f"Network: {'allowed' if settings.allow_network else 'offline mode'}")
    try:
        from .actions import BROWSER_NAMES, find_browser, normalize_browser
        pref = normalize_browser(getattr(settings, "browser", "brave"))
        _key, exe = find_browser(pref)
        lines.append(f"Browser: {BROWSER_NAMES[pref]}"
                     + (f" found ({exe})" if exe else
                        " NOT found — sites/videos open in the default browser"
                        if pref != "default" else ""))
    except Exception:
        pass
    try:
        import yt_dlp  # noqa: F401
        lines.append("YouTube direct play: ok (yt-dlp installed)")
    except ImportError:
        lines.append("YouTube direct play: ok via search-page parsing "
                     "(yt-dlp optional backup)")
    return lines


class Speaker:
    """Queued TTS with a fallback chain, a watchdog and a visible status.

    ``status`` is always human-readable ("Voice: on (SAPI)",
    "Voice: OFF — ..."); ``error`` holds the last failure reason.
    ``on_status(status)`` and ``on_speaking(bool)`` callbacks fire from
    the worker thread — UIs should forward them through a queue.

    Reliability rules (the "only the first reply speaks" fix):
    * every chunk runs in a supervised thread with a time budget — a
      backend that hangs is interrupted and the chunk retries on the
      next backend instead of blocking the queue forever;
    * a backend that returns near-instantly for a long chunk is treated
      as a silent no-op failure, not a success;
    * interrupt/barge-in never poisons the next utterance (backends use
      fresh engines/voices per utterance, and the interrupt flag is
      cleared when the next utterance starts);
    * if every backend fails for one reply, voice is NOT dead for the
      session — the next reply retries the whole chain from the top;
    * is_speaking is always reset, even on errors.
    """

    def __init__(self, enabled: bool = True, rate: int = 175, voice: str = "",
                 backend_factories=None, log=None,
                 speech_timeout: float | None = None):
        self.enabled = enabled
        self.rate = rate
        self.voice = voice
        self._factories = backend_factories or default_backend_factories()
        self._log = log or (lambda msg: print(msg, flush=True))
        # Test hook / hard cap: max seconds one chunk may take.
        self._speech_timeout = speech_timeout
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._backend = None
        self._backend_index = 0
        self._interrupt = threading.Event()
        self._stopped = False
        self._dead = False  # kept for compatibility; failures now retry
        self._pending = 0
        self._idle = threading.Condition()
        self.is_speaking = False
        self.current_text = ""       # what Ma is saying right now (echo guard)
        self.speaking_started_at = 0.0
        self.backend_name: str | None = None
        self.error: str | None = None
        self.on_speaking = None  # callable(bool)
        self.on_status = None    # callable(str)
        self.status = ("Voice: starting…" if enabled
                       else "Voice: OFF (disabled in settings)")

    @property
    def available(self) -> bool:
        """True once a backend has actually spoken (or is ready to)."""
        return self.enabled and self.backend_name is not None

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

    def _notify_speaking(self, on: bool) -> None:
        self.is_speaking = on
        if self.on_speaking:
            try:
                self.on_speaking(on)
            except Exception:
                pass  # a broken UI callback must never kill speech

    # -- lifecycle -----------------------------------------------------------
    def start(self) -> bool:
        """Start (or retry after a failure) the TTS worker thread."""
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
        waits in the queue instead of being dropped. Every reply goes
        through here; a past failure never blocks later replies."""
        if not text or not text.strip():
            return False
        if not self.enabled:
            self._set_status("Voice: OFF (disabled in settings)")
            return False
        if not (self._thread and self._thread.is_alive()) and not self._stopped:
            self.start()  # worker died or never started: revive it
        with self._idle:
            self._pending += 1
        self._queue.put(text[:1200])
        return True

    def interrupt(self) -> None:
        """Stop current speech and drop anything queued (barge-in).
        Safe to call while idle: the next utterance clears the flag."""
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
    def _chunk_budget(self, chunk: str) -> float:
        """Seconds a chunk may take before the watchdog intervenes."""
        if self._speech_timeout is not None:
            return self._speech_timeout
        words = max(1, len(chunk.split()))
        expected = words / max(60, self.rate) * 60.0
        return min(120.0, max(10.0, expected * 2.5 + 5.0))

    def _next_backend(self):
        """Create the next backend in the chain, or None when exhausted.
        prepare() runs later, inside the supervised attempt thread, so
        COM objects are created on the thread that uses them."""
        if self._backend_index >= len(self._factories):
            return None
        name, label, factory = self._factories[self._backend_index]
        self._backend_index += 1
        try:
            backend = factory(self.rate, self.voice)
        except Exception as exc:
            self._log(f"[Ma voice] {label} unavailable: {exc}")
            self.error = f"{label}: {exc}"
            return self._next_backend()
        backend.name = getattr(backend, "name", name)
        backend.label = getattr(backend, "label", label)
        return backend

    def _attempt(self, backend, chunk: str) -> None:
        """Run one backend on one chunk under the watchdog.

        Raises on failure/hang/silent-no-op so the caller can fall back.
        """
        outcome: dict = {}

        def target() -> None:
            try:
                try:
                    backend.prepare()
                except BaseException as exc:
                    exc.unavailable = True  # type: ignore[attr-defined]
                    raise
                backend.speak(chunk, self._interrupt)
            except BaseException as exc:  # report, never die silently
                outcome["error"] = exc

        worker = threading.Thread(target=target, name="ma-tts-attempt",
                                  daemon=True)
        started = time.time()
        worker.start()
        worker.join(timeout=self._chunk_budget(chunk))
        elapsed = time.time() - started
        if worker.is_alive():
            self._log(f"[Ma voice] {backend.label} hung for "
                      f"{elapsed:.0f}s on one chunk — interrupting it "
                      f"and retrying on the next backend")
            try:
                backend.interrupt()
            except Exception:
                pass
            worker.join(timeout=1.0)  # grace; abandon if still stuck
            raise BackendUnavailable(
                f"{backend.label} hung while speaking (watchdog)")
        if "error" in outcome:
            raise outcome["error"]
        words = len(chunk.split())
        if (words >= 10 and elapsed < 0.25
                and not self._interrupt.is_set()):
            # Real speech of 10+ words cannot finish in a blink; this
            # backend silently did nothing (the reused-engine bug).
            raise BackendUnavailable(
                f"{backend.label} returned instantly without speaking")

    def _speak_chunk(self, chunk: str) -> bool:
        """Speak one chunk, falling through backends on any failure."""
        while True:
            if self._interrupt.is_set():
                return True  # user barged in; not a backend failure
            if self._backend is None:
                self._backend = self._next_backend()
                if self._backend is None:
                    return False
                self.backend_name = self._backend.name
                self._set_status(f"Voice: starting ({self._backend.label})…")
            backend = self._backend
            try:
                self._attempt(backend, chunk)
                self._set_status(f"Voice: on ({backend.label})")
                return True
            except Exception as exc:
                if getattr(exc, "unavailable", False):
                    self._log(f"[Ma voice] {backend.label} unavailable: {exc}")
                else:
                    self._log(f"[Ma voice] {backend.label} failed while "
                              f"speaking: {exc}")
                self.error = f"{backend.label}: {exc}"
                try:
                    backend.close()
                except Exception:
                    pass
                self._backend = None
                self.backend_name = None
                if self._interrupt.is_set():
                    return True

    def _chain_failed(self) -> None:
        """Every backend failed for this reply. Report loudly, but reset
        the chain so the NEXT reply tries again from the top instead of
        voice staying dead for the whole session."""
        reason = self.error or "no TTS backend available"
        self._set_status(
            f"Voice: OFF — could not start speech ({reason}). "
            f"Run: {INSTALL_HINT}, then: python -m ma --voice-test",
            error=reason)
        self._backend = None
        self._backend_index = 0
        self.backend_name = None

    def _run(self) -> None:
        while True:
            text = self._queue.get()
            if text is None:
                break
            # Clear any stale barge-in flag from while we were idle, so
            # it can never mute this or later utterances.
            self._interrupt.clear()
            self.current_text = text
            self.speaking_started_at = time.time()
            try:
                self._notify_speaking(True)
                for chunk in chunk_sentences(text):
                    if self._interrupt.is_set():
                        break
                    if not self._speak_chunk(chunk):
                        self._chain_failed()
                        break  # skip rest of this reply; next one retries
            except Exception as exc:  # worker must survive anything
                self._log(f"[Ma voice] unexpected speech error: {exc}")
                self.error = str(exc)
                self._backend = None
                self._backend_index = 0
                self.backend_name = None
            finally:
                self.current_text = ""
                self._notify_speaking(False)
                with self._idle:
                    self._pending = max(0, self._pending - 1)
                    self._idle.notify_all()
        if self._backend is not None:
            try:
                self._backend.close()
            except Exception:
                pass
            self._backend = None


# --------------------------------------------------------------------------
# Stop-mid-speech: "stop" while Ma is reading a long paragraph.
# --------------------------------------------------------------------------

STOP_PHRASES = {"stop", "stop talking", "stop speaking", "please stop",
                "quiet", "be quiet", "enough", "shut up", "stop it",
                "ok stop", "okay stop", "ma stop", "jarvis stop",
                "hey ma stop", "hey jarvis stop", "pause"}
# Mishearings of a shouted "stop" over Ma's own voice.
STOP_LIKE = {"stop", "top", "stap", "stopp", "quiet", "enough", "pause"}


def _norm_words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split()


def is_stop_command(transcript: str, spoken_text: str = "",
                    seconds_since_start: float | None = None) -> bool:
    """True if a transcript heard WHILE Ma speaks is the user saying stop.

    Deliberately sensitive (the user shouted "stop" 8 times and Ma kept
    reading): ANY stop-like word in a short transcript counts, repeated
    stop always counts, fuzzy mishearings ("top", "stap") count. The
    only echo guard left: a single stop word that is literally part of
    the sentence Ma is speaking, unaddressed and unrepeated, is ignored.
    Energy barge-in (below) is the primary path; this is the backup.
    """
    if seconds_since_start is not None and seconds_since_start < 0.3:
        return False
    words = _norm_words(transcript)
    if not words:
        return False
    phrase = " ".join(words)
    addressed = phrase.startswith(("ma ", "jarvis ", "hey ma ", "hey jarvis "))
    stop_hits = sum(1 for w in words if w in STOP_LIKE)
    repeated = stop_hits >= 2
    is_stop = (phrase in STOP_PHRASES or repeated
               or (stop_hits >= 1 and len(words) <= 6))
    if not is_stop:
        return False
    spoken_words = _norm_words(spoken_text)
    if spoken_words and not addressed and not repeated:
        # Echo only if Ma herself just said that stop word in context.
        if stop_hits == 1 and len(words) == 1 and words[0] in spoken_words:
            return False
        overlap = sum(1 for w in words if w in spoken_words)
        if len(words) > 3 and overlap / len(words) > 0.7:
            return False
    return True


def frame_rms(raw: bytes) -> float:
    """RMS energy of 16-bit mono PCM bytes (0..32768)."""
    if len(raw) < 2:
        return 0.0
    from array import array
    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    if not samples:
        return 0.0
    return (sum(s * s for s in samples) / len(samples)) ** 0.5


class BargeInDetector:
    """Energy barge-in while Ma speaks through the speakers.

    The mic hears Ma's own TTS echo at a fairly steady level: that is
    the baseline, learned in the first moments and tracked slowly.
    The user shouting "stop" close to the mic is much louder than the
    echo, so sustained energy well above baseline = user interrupting,
    with NO recognition latency. Echo alone never triggers.
    """

    def __init__(self, grace_seconds: float = 0.5,
                 baseline_seconds: float = 0.6,
                 ratio: float = 2.0, min_excess: float = 350.0,
                 sustain_frames: int = 3):
        self.grace_seconds = grace_seconds
        self.baseline_seconds = baseline_seconds
        self.ratio = ratio
        self.min_excess = min_excess
        self.sustain_frames = sustain_frames
        self.baseline: float | None = None
        self.peak = 0.0
        self._started: float | None = None
        self._loud_run = 0

    @property
    def threshold(self) -> float:
        base = self.baseline or 0.0
        return max(base * self.ratio, base + self.min_excess)

    def feed(self, rms: float, now: float) -> bool:
        """Feed one frame's RMS; True = user is barging in, stop now."""
        if self._started is None:
            self._started = now
        elapsed = now - self._started
        self.peak = max(self.peak, rms)
        if elapsed < self.baseline_seconds:
            # Learn the TTS echo level (median-ish via EMA, ignore spikes
            # only mildly so a loud echo still sets a high baseline).
            self.baseline = rms if self.baseline is None else \
                0.6 * self.baseline + 0.4 * rms
            return False
        if elapsed < self.grace_seconds:
            return False
        if rms > self.threshold:
            self._loud_run += 1
            return self._loud_run >= self.sustain_frames
        self._loud_run = 0
        # Track slow echo drift, never chase the user's voice upward.
        if self.baseline is not None and rms < self.threshold:
            self.baseline = 0.97 * self.baseline + 0.03 * rms
        return False



WHISPER_PROMPT = (
    "Ma, Jarvis, hey Ma, hey Jarvis, wake up, sleep, stop, pause, mute, "
    "unmute, next song, open YouTube and play Paro song, open Brave, "
    "open WhatsApp, open Spotify, open VS Code, remove tab, new tab, "
    "close tab, weather, remind me, tell me a joke, more details, "
    "show text, hide text, volume up, volume down, screenshot, "
    "battery percentage, dark mode, blinding lights, Paro, "
    "play blinding lights, more details, show text, hide text, "
    "open downloads folder, type, press enter, Nayeem, Grim-Flame."
)


def whisper_language(stt_language: str) -> str:
    """en-IN -> en (Whisper language code); empty means auto-detect."""
    code = (stt_language or "").split("-")[0].strip().lower()
    return code or "en"


def audio_to_float32(audio) -> list[float]:
    """SpeechRecognition AudioData -> mono 16 kHz float32 samples."""
    raw = audio.get_raw_data(convert_rate=16000, convert_width=2)
    try:
        import numpy as np
        return (np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                / 32768.0)
    except ImportError:
        from array import array
        samples = array("h")
        samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
        return [value / 32768.0 for value in samples]


def normalize_gain(samples):
    """Boost quiet captures before Whisper; leave loud audio alone.

    Peak-normalise to 0.9 only when the peak is low (<0.5), with the
    gain capped so pure noise is not amplified into fake speech.
    Works for numpy arrays and plain lists (tests)."""
    try:
        peak = max((abs(float(s)) for s in samples), default=0.0)
    except TypeError:
        return samples
    if peak <= 0.01 or peak >= 0.5:
        return samples
    gain = min(0.9 / peak, 12.0)
    try:
        return samples * gain  # numpy path
    except TypeError:
        return [float(s) * gain for s in samples]


def load_whisper_model(model_name: str):
    """Load faster-whisper on CPU int8 (tuned for i7 / 16 GB / no GPU).

    First use downloads the model (~500 MB for small.en, ~150 MB base.en) into the local
    Hugging Face cache; later starts load from disk.
    """
    from faster_whisper import WhisperModel
    return WhisperModel(model_name, device="cpu", compute_type="int8",
                        cpu_threads=max(2, min(8, (os.cpu_count() or 4) - 2)))


class Listener:
    """Speech recognition built to run for hours without dying.

    Reliability rules (the "stop stop and it doesn't listen" fix):
    * the microphone is reopened for EVERY listen — a wedged PyAudio
      stream can never poison later listens;
    * EVERY exception is caught (PyAudio/OSError/RequestError/unknown
      speech/timeouts): listen() never raises into the voice loop;
    * recognition runs in a supervised thread with a hard timeout, so a
      hung network call to the recogniser cannot block listening for
      minutes — it is abandoned and the next listen proceeds;
    * after failures the recogniser is rebuilt and the room recalibrated,
      with capped energy threshold (calibrating while a song plays used
      to push the threshold so high that "stop" was never heard);
    * exponential-ish backoff between failed attempts, heartbeat/status
      exposed for the HUD ("Listening…", "Listening restarted…").
    """

    CALIBRATION_TTL = 90.0        # seconds between room recalibrations
    MAX_ENERGY_THRESHOLD = 1200   # cap: loud rooms/music must not deafen Ma
    MIN_ENERGY_THRESHOLD = 50

    def __init__(self, language: str = "en-IN", sr_module=None,
                 microphone_factory=None, recognizer_factory=None,
                 clock=time.monotonic, sleep=time.sleep, log=None,
                 recognition_timeout: float = 8.0,
                 engine: str = "auto", whisper_model: str = "small.en",
                 whisper_factory=None, status_callback=None):
        self.language = language or "en-IN"
        self.engine = (engine or "auto").lower()
        if self.engine not in ("auto", "whisper", "google"):
            self.engine = "auto"
        self.whisper_model_name = whisper_model or "small.en"
        self._whisper_factory = whisper_factory
        self._status_callback = status_callback
        self._whisper = None
        self._whisper_state = "off"  # off|loading|ready|failed
        self._whisper_error: str | None = None
        self.backend = "google"      # backend that last transcribed
        self.available = False
        self.error: str | None = None
        self.status = "Listening: starting…"
        self.heartbeat_at = clock()
        self.consecutive_errors = 0
        self.total_listens = 0
        self._clock, self._sleep = clock, sleep
        self._log = log or (lambda msg: print(msg, flush=True))
        self._recognition_timeout = recognition_timeout
        self._microphone_factory = microphone_factory
        self._recognizer_factory = recognizer_factory
        self._recognizer = None
        self._calibrated_at = 0.0
        if sr_module is not None:
            self._sr = sr_module
        else:
            try:
                import speech_recognition as sr
                self._sr = sr
            except ImportError as exc:
                self._sr = None
                self.error = f"SpeechRecognition not installed ({exc})"
                self.status = "Listening: OFF (speech recognition missing)"
                return
        try:
            self._recognizer = self._new_recognizer()
            self.available = True
            self.status = "Listening…"
        except Exception as exc:  # never die in the constructor
            self.error = f"recogniser failed to start: {exc}"
            self.status = f"Listening: OFF ({self.error})"
        if self.available and self.engine in ("auto", "whisper"):
            self._start_whisper_load()  # background: startup never blocks

    # -- internals ---------------------------------------------------------
    def _new_recognizer(self):
        recognizer = (self._recognizer_factory() if self._recognizer_factory
                      else self._sr.Recognizer())
        recognizer.dynamic_energy_threshold = False  # no slow drift deafness
        recognizer.energy_threshold = 300
        recognizer.pause_threshold = 0.9  # do not cut him off mid-sentence
        recognizer.non_speaking_duration = 0.5
        return recognizer

    def _reset_recognizer(self) -> None:
        try:
            self._recognizer = self._new_recognizer()
        except Exception as exc:
            self.error = f"recogniser rebuild failed: {exc}"
        self._calibrated_at = 0.0

    def _microphone(self):
        if self._microphone_factory is not None:
            return self._microphone_factory()
        return self._sr.Microphone()

    def _beat(self, status: str | None = None) -> None:
        self.heartbeat_at = self._clock()
        if status:
            self.status = status
            if self._status_callback:
                try:
                    self._status_callback(status)
                except Exception:
                    pass

    # -- faster-whisper (primary STT, lazy background load) ----------------
    def _start_whisper_load(self) -> None:
        if self._whisper_state in ("loading", "ready"):
            return
        self._whisper_state = "loading"
        self._beat(f"Listening… (loading Whisper {self.whisper_model_name}; "
                   "first run downloads the model, Google meanwhile)")

        def load() -> None:
            try:
                factory = self._whisper_factory or load_whisper_model
                self._whisper = factory(self.whisper_model_name)
                self._whisper_state = "ready"
                self._log(f"[Ma listening] Whisper {self.whisper_model_name} "
                          "ready (CPU int8)")
                self._beat(f"Listening… (Whisper {self.whisper_model_name})")
            except Exception as exc:
                self._whisper = None
                self._whisper_state = "failed"
                self._whisper_error = f"{type(exc).__name__}: {exc}"
                self._log(f"[Ma listening] Whisper unavailable "
                          f"({self._whisper_error}) — using Google "
                          "speech recognition")
                self._beat("Listening… (Google)")

        threading.Thread(target=load, name="ma-whisper-load",
                         daemon=True).start()

    @property
    def whisper_ready(self) -> bool:
        return self._whisper_state == "ready" and self._whisper is not None

    def _transcribe_whisper(self, audio, phrase_limit: float) -> str | None:
        samples = normalize_gain(audio_to_float32(audio))
        # Accuracy first: full beam search. Short stop chunks slightly
        # smaller beam for speed; energy barge-in covers instant stop.
        beam = 3 if phrase_limit <= 3.0 else 5
        segments, info = self._whisper.transcribe(
            samples,
            language=whisper_language(self.language),
            beam_size=beam,
            best_of=5,
            vad_filter=True,
            # Gentle VAD: quiet speech must not be trimmed away.
            vad_parameters={"threshold": 0.35,
                            "min_silence_duration_ms": 700,
                            "speech_pad_ms": 300},
            initial_prompt=WHISPER_PROMPT,
            condition_on_previous_text=False,
            temperature=0.0,
        )
        segments = list(segments)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        probs = [getattr(s, "avg_logprob", None) for s in segments]
        probs = [p for p in probs if p is not None]
        conf = (f" avg_logprob={sum(probs)/len(probs):.2f}" if probs else "")
        lang_p = getattr(info, "language_probability", None)
        if lang_p is not None:
            conf += f" lang_prob={lang_p:.2f}"
        self._log(f"[Ma listening] backend=whisper:{self.whisper_model_name}"
                  f"{conf} heard={text!r}")
        return text or None

    def _calibrate(self, source, force: bool = False) -> None:
        if not force and self._clock() - self._calibrated_at < self.CALIBRATION_TTL:
            return
        try:
            self._recognizer.adjust_for_ambient_noise(source, duration=0.5)
        except Exception:
            pass  # calibration is best-effort; listening still proceeds
        # Cap the threshold: calibrating over music/speech must not make
        # Ma deaf to a normal speaking voice afterwards.
        try:
            threshold = float(self._recognizer.energy_threshold)
            self._recognizer.energy_threshold = max(
                self.MIN_ENERGY_THRESHOLD,
                min(self.MAX_ENERGY_THRESHOLD, threshold))
        except Exception:
            pass
        self._calibrated_at = self._clock()

    def _recognize(self, audio, phrase_limit: float = 14.0) -> str | None:
        """Recognise with a hard timeout; a hung call is abandoned
        (daemon thread) instead of blocking the voice loop for minutes.

        Backend order (MA_STT): auto/whisper -> faster-whisper when the
        model is ready, Google while it loads or if Whisper fails;
        google -> Google only.
        """
        outcome: dict = {}

        def target() -> None:
            if self.engine in ("auto", "whisper") and self.whisper_ready:
                try:
                    outcome["text"] = self._transcribe_whisper(
                        audio, phrase_limit)
                    outcome["backend"] = f"whisper:{self.whisper_model_name}"
                    return
                except BaseException as exc:
                    self._log(f"[Ma listening] Whisper failed ({exc}) — "
                              "falling back to Google for this phrase")
            try:
                outcome["text"] = self._recognizer.recognize_google(
                    audio, language=self.language)
                outcome["backend"] = "google"
            except BaseException as exc:  # reported, never propagated raw
                outcome["error"] = exc

        worker = threading.Thread(target=target, name="ma-stt",
                                  daemon=True)
        worker.start()
        worker.join(timeout=self._recognition_timeout)
        if worker.is_alive():
            raise TimeoutError(
                f"speech recognition timed out after "
                f"{self._recognition_timeout:.0f}s")
        if "error" in outcome:
            raise outcome["error"]
        self.backend = outcome.get("backend", "google")
        text = (outcome.get("text") or "").strip()
        return text or None

    def _is_normal_miss(self, exc: BaseException) -> bool:
        """Silence / unintelligible speech is normal, not an error."""
        names = {type(exc).__name__}
        for attr in ("WaitTimeoutError", "UnknownValueError"):
            cls = getattr(self._sr, attr, None)
            if cls is not None and isinstance(exc, cls):
                return True
        return bool(names & {"WaitTimeoutError", "UnknownValueError"})

    def _listen_once(self, timeout: float, phrase_limit: float,
                     force_calibrate: bool = False,
                     speaking: bool = False) -> str | None:
        self._beat("Listening…")
        # Fresh microphone stream every time: PyAudio streams wedge.
        with self._microphone() as source:
            if speaking:
                # Never calibrate over Ma's own voice (it deafens Ma);
                # drop the threshold so a shouted "stop" is captured.
                self._recognizer.energy_threshold = min(
                    float(self._recognizer.energy_threshold), 150)
                self._recognizer.pause_threshold = 0.35
            else:
                self._calibrate(source, force=force_calibrate)
                self._recognizer.pause_threshold = 0.9
            audio = self._recognizer.listen(
                source, timeout=timeout,
                phrase_time_limit=min(phrase_limit, 1.5) if speaking
                else phrase_limit)
        self._beat("Listening… (understanding)")
        text = self._recognize(audio, phrase_limit)
        self._beat("Listening…")
        return text

    def listen(self, timeout: float = 5.0, phrase_limit: float = 16.0,
               retry: bool = True, speaking: bool = False) -> str | None:
        """Blocking — call from a worker thread. NEVER raises.

        Retries once with a rebuilt recogniser + fresh calibration after
        a real error; backs off briefly so a broken mic cannot spin.
        """
        if not self.available:
            return None
        attempts = 2 if retry else 1
        for attempt in range(attempts):
            self.total_listens += 1
            self._beat("Listening…")
            try:
                text = self._listen_once(
                    timeout, phrase_limit,
                    force_calibrate=(attempt > 0), speaking=speaking)
                self.consecutive_errors = 0
                self.error = None
                self._beat("Listening…")
                return text
            except (KeyboardInterrupt, SystemExit):
                raise
            except BaseException as exc:
                if self._is_normal_miss(exc):
                    self.consecutive_errors = 0
                    self._beat("Listening…")
                    return None
                self.consecutive_errors += 1
                self.error = f"{type(exc).__name__}: {exc}"
                self._log(f"[Ma listening] error "
                          f"#{self.consecutive_errors}: {self.error} — "
                          f"rebuilding recogniser and retrying")
                self._reset_recognizer()
                self._beat("Listening restarted…")
                if attempt + 1 < attempts:
                    # Exponential-ish backoff, capped, never a busy spin.
                    self._sleep(min(2.0, 0.25 * (2 ** self.consecutive_errors)))
        self._beat("Listening…")
        return None


    def watch_for_stop(self, is_speaking, on_stop=None, beat=None,
                       max_seconds: float = 120.0) -> bool:
        """Continuous energy barge-in while Ma speaks. Returns True if
        the user barged in (on_stop called). The mic stream stays OPEN
        the whole time — the old listen->recognise cycle closed the mic
        during recognition, so shouted stops were simply never heard.
        Falls back to short recognition chunks if no raw stream."""
        if not self.available:
            return False
        detector = BargeInDetector()
        started = self._clock()
        try:
            with self._microphone() as source:
                stream = getattr(source, "stream", None)
                if stream is None or not hasattr(stream, "read"):
                    raise RuntimeError("no raw mic stream")
                chunk = int(getattr(source, "CHUNK", 1024) or 1024)
                self._log("[Ma stop] watching for barge-in while speaking")
                while is_speaking() and \
                        self._clock() - started < max_seconds:
                    raw = stream.read(chunk)
                    if beat:
                        beat()
                    if detector.feed(frame_rms(raw), self._clock()):
                        self._log(
                            f"[Ma stop] BARGE-IN heard "
                            f"(peak={detector.peak:.0f} "
                            f"baseline={detector.baseline or 0:.0f} "
                            f"threshold={detector.threshold:.0f}) — stopping")
                        if on_stop:
                            on_stop()
                        return True
                self._log(f"[Ma stop] speech ended, no barge-in "
                          f"(peak={detector.peak:.0f} "
                          f"baseline={detector.baseline or 0:.0f})")
                return False
        except Exception as exc:
            self._log(f"[Ma stop] raw stream unavailable ({exc}); "
                      "falling back to short stop listens")
        # Fallback: short, low-threshold recognition chunks.
        while is_speaking() and self._clock() - started < max_seconds:
            heard = self.listen(timeout=1.5, phrase_limit=1.5,
                                retry=False, speaking=True)
            if beat:
                beat()
            self._log(f"[Ma stop] fallback heard={heard!r}")
            if heard and is_stop_command(heard):
                if on_stop:
                    on_stop()
                return True
        return False


class VoiceLoopSupervisor:
    """Watchdog for the background voice loop.

    The worker runs ``step(beat)`` repeatedly; every step must heartbeat.
    If the heartbeat goes stale (mic/recognition hung) or the worker
    thread dies, the watchdog starts a replacement generation and the
    old worker exits when it eventually returns. Exceptions inside a
    step are caught, logged and backed off — the loop survives hours,
    broken mics and network stalls. Status is exposed for the HUD.
    """

    def __init__(self, step, status_callback=None, log=None,
                 heartbeat_timeout: float = 25.0,
                 check_interval: float = 1.0, clock=time.monotonic,
                 sleep=time.sleep):
        self._step = step
        self._status_callback = status_callback
        self._log = log or (lambda msg: print(msg, flush=True))
        self.heartbeat_timeout = heartbeat_timeout
        self.check_interval = check_interval
        self._clock, self._sleep = clock, sleep
        self.status = "Listening: starting…"
        self.heartbeat_at = clock()
        self.restarts = 0
        self.errors = 0
        self._generation = 0
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._watchdog: threading.Thread | None = None
        self._lock = threading.Lock()

    # -- status / heartbeat --------------------------------------------------
    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self._log(f"[Ma listening] {status}")
            if self._status_callback:
                try:
                    self._status_callback(status)
                except Exception:
                    pass

    def beat(self, status: str | None = None) -> None:
        self.heartbeat_at = self._clock()
        if status:
            self._set_status(status)

    # -- worker ---------------------------------------------------------------
    def _run_worker(self, generation: int) -> None:
        consecutive = 0
        while not self._stop.is_set() and generation == self._generation:
            self.beat()
            try:
                keep_going = self._step(self.beat)
                consecutive = 0
                self.beat("Listening…")
                if keep_going is False:
                    break
            except (KeyboardInterrupt, SystemExit):
                break
            except BaseException as exc:
                consecutive += 1
                self.errors += 1
                self._log(f"[Ma listening] voice loop error: "
                          f"{type(exc).__name__}: {exc} — recovering")
                self._set_status("Listening restarted…")
                self.beat()
                self._sleep(min(3.0, 0.3 * (2 ** min(consecutive, 4))))

    def _start_worker_locked(self) -> None:
        self._generation += 1
        generation = self._generation
        self.heartbeat_at = self._clock()
        self._worker = threading.Thread(
            target=self._run_worker, args=(generation,),
            name=f"ma-voice-loop-{generation}", daemon=True)
        self._worker.start()

    # -- watchdog ---------------------------------------------------------------
    def check_watchdog(self, now: float | None = None) -> bool:
        """Restart the worker if it died or its heartbeat is stale.
        Returns True if a restart happened. Deterministic for tests."""
        if self._stop.is_set():
            return False
        now = self._clock() if now is None else now
        with self._lock:
            worker = self._worker
            stale = now - self.heartbeat_at > self.heartbeat_timeout
            dead = worker is None or not worker.is_alive()
            if not (stale or dead):
                return False
            if worker is not None and worker.is_alive() and not stale:
                return False
            self.restarts += 1
            reason = "hung" if stale and not dead else "stopped"
            self._log(f"[Ma listening] voice loop {reason} — restarting "
                      f"(restart #{self.restarts})")
            self._set_status("Listening restarted…")
            self._start_worker_locked()
            self._set_status("Listening…")
            return True

    def _watchdog_loop(self) -> None:
        while not self._stop.wait(self.check_interval):
            try:
                self.check_watchdog()
            except BaseException as exc:  # watchdog itself must survive
                self._log(f"[Ma listening] watchdog error: {exc}")

    # -- lifecycle ---------------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._start_worker_locked()
        if self._watchdog is None or not self._watchdog.is_alive():
            self._watchdog = threading.Thread(
                target=self._watchdog_loop, name="ma-voice-watchdog",
                daemon=True)
            self._watchdog.start()
        self._set_status("Listening…")

    def stop(self) -> None:
        self._stop.set()
        self._generation += 1  # old workers exit on return
        self._set_status("Listening: off")

    @property
    def running(self) -> bool:
        return bool(self._worker and self._worker.is_alive()
                    and not self._stop.is_set())
