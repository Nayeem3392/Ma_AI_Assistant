"""Jarvis HUD with summon/sleep presence.

Ma lives as a small floating arc-reactor orb (always on top, draggable).
Call "Ma" or "Jarvis" — or click the orb — and a COMPACT orb card
(about 260x300) animates onto the screen, listening. No chat text is
shown by default: say "show text" / "expand" (or click the expand
button) for the full panel, "hide text" / "shrink" to go compact again.
Long/list/code answers expand automatically. Say "sleep" / "hide" /
"that's all" and it shrinks
back to the mini orb, where only wake phrases act. "Shutdown assistant"
closes fully. Right-click the orb for Open / Sleep / Voice / Exit.
Ctrl+Alt+M toggles summon/sleep while the app has focus (Tkinter cannot
register a true system-wide hotkey without extra dependencies).

All brain/voice work runs on worker threads with an event queue; the UI
thread only draws, so it never freezes. One background voice loop only.
"""
from __future__ import annotations

import json
import math
import queue
import threading
import time
import tkinter as tk
from tkinter import font as tkfont

from . import __version__, answers
from .brain import Assistant
from .presence import PresenceController
from .voice import Listener, Speaker, VoiceLoopSupervisor, is_stop_command

BG = "#05070f"
PANEL = "#0b1020"
INK = "#e8f4ff"
MUTED = "#7d93b2"
STATE_COLORS = {"idle": "#22d3ee", "listening": "#34d399",
                "thinking": "#a78bfa", "speaking": "#fbbf24",
                "asleep": "#3d5a73"}
CHIPS = ["What time is it?", "Weather", "Tell me a joke", "System info",
         "Show my todos", "Sleep"]
HUD_W, HUD_H = 460, 720          # expanded (text panel) size
COMPACT_W, COMPACT_H = 260, 300  # default summoned size: orb card only
MINI = 118


class Hud:
    def __init__(self, assistant: Assistant, speaker: Speaker):
        self.assistant = assistant
        self.speaker = speaker
        self.listener = Listener(language=assistant.settings.stt_language,
                 engine=getattr(assistant.settings, 'stt_engine', 'auto'),
                 whisper_model=getattr(assistant.settings, 'whisper_model', 'small.en'))
        self.presence = PresenceController(
            awake=bool(getattr(assistant.settings, "start_awake", False)))
        self.voice_on = bool(assistant.settings.voice_enabled)
        self.state = "idle" if self.presence.awake else "asleep"
        self._events: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self._start = time.time()
        self._animating = False
        self._voice_stop = threading.Event()
        self._voice_supervisor: VoiceLoopSupervisor | None = None
        self._no_mic_warned = False
        self._voice_warned = False
        self._exiting = False
        self.expanded = False  # compact orb card by default

        # Mini orb window (the always-present face of Ma).
        self.root = tk.Tk()
        self.root.title("Ma")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG)
        try:
            self.root.wm_attributes("-transparentcolor", BG)
        except tk.TclError:
            pass  # non-Windows: dark square behind the orb
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{MINI}x{MINI}+{sw - MINI - 24}+{sh - MINI - 64}")
        self.mini_canvas = tk.Canvas(self.root, width=MINI, height=MINI, bg=BG,
                                     highlightthickness=0, cursor="hand2")
        self.mini_canvas.pack()
        self.mini_canvas.bind("<ButtonPress-1>", self._mini_press)
        self.mini_canvas.bind("<B1-Motion>", self._mini_drag)
        self.mini_canvas.bind("<ButtonRelease-1>", self._mini_release)
        self.mini_canvas.bind("<Button-3>", self._mini_menu)

        # Summoned window: compact orb card, hidden until summoned.
        # Text panel expands only on demand ("show text" / expand button).
        self.hud = tk.Toplevel(self.root)
        self.hud.title(f"Ma v{__version__} — AI Assistant")
        pos_x, pos_y = self._load_position(sw, sh)
        self.hud.geometry(f"{COMPACT_W}x{COMPACT_H}+{pos_x}+{pos_y}")
        self.hud.minsize(COMPACT_W, COMPACT_H)
        self.hud.configure(bg=BG)
        self.hud.protocol("WM_DELETE_WINDOW", lambda: self._sleep())
        self._build()
        if not self.presence.awake:
            self.hud.withdraw()

        self.assistant.is_speaking = lambda: self.speaker.is_speaking
        self.assistant.on_reminder = lambda msg: self._events.put(("reminder", msg, ""))
        self.assistant.start_scheduler()
        self.speaker.on_speaking = lambda on: self._events.put(
            ("state", "speaking" if on else "", ""))
        self.speaker.on_status = lambda status: self._events.put(
            ("voice_status", status, ""))
        self._voice_status_changed(self.speaker.status)
        # Ctrl+Alt+M toggles presence while the app has focus.
        for window in (self.root, self.hud):
            window.bind_all("<Control-Alt-m>", lambda _e: self._toggle())
            window.bind_all("<Control-Alt-M>", lambda _e: self._toggle())
            window.bind_all("<Escape>", lambda _e: self._stop_speaking())
        self._register_global_hotkeys()
        print(f"Ma AI Assistant v{__version__} — compact HUD, "
              "say stop / click orb / Ctrl+Alt+S to cut speech")
        self._say("Ma", "Online. Call Ma or Jarvis, click the orb, or type below. "
                        "Say sleep to hide me.")
        self.root.after(16, self._tick)
        self.root.after(60, self._poll)
        self._start_voice_loop()

    def _register_global_hotkeys(self) -> None:
        """System-wide Ctrl+Alt+S (and Esc while speaking) stop, if the
        optional `keyboard` package is installed. Never fatal."""
        try:
            import keyboard
        except Exception:
            return
        def stop() -> None:
            if self.speaker.is_speaking:
                self._events.put(("stop_speaking", "stop (hotkey)", ""))
        try:
            keyboard.add_hotkey("ctrl+alt+s", stop)
            keyboard.add_hotkey("esc", stop)
        except Exception:
            pass

    # -- layout ------------------------------------------------------------
    def _build(self) -> None:
        header = tk.Frame(self.hud, bg=BG)
        header.pack(fill="x", padx=12, pady=(8, 0))
        title_font = tkfont.Font(family="Segoe UI", size=16, weight="bold")
        tk.Label(header, text="MA", font=title_font, fg=INK, bg=BG).pack(side="left")
        tk.Label(header, text=f"  AI ASSISTANT  v{__version__}",
                 font=("Segoe UI", 9),
                 fg=MUTED, bg=BG).pack(side="left", pady=(8, 0))
        self.expand_button = tk.Button(
            header, text="⤢ Text", command=lambda: self._set_expanded(
                not self.expanded), bg=PANEL, fg=MUTED,
            activebackground="#16213f", activeforeground=INK, relief="flat",
            bd=0, cursor="hand2", font=("Segoe UI", 9), padx=8, pady=4)
        self.expand_button.pack(side="right", padx=(8, 0))
        tk.Button(header, text="Sleep", command=self._sleep, bg=PANEL, fg=MUTED,
                  activebackground="#16213f", activeforeground=INK, relief="flat",
                  bd=0, cursor="hand2", font=("Segoe UI", 9),
                  padx=10, pady=4).pack(side="right", padx=(8, 0))
        self.topmost = tk.BooleanVar(value=True)
        tk.Checkbutton(header, text="On top", variable=self.topmost, fg=MUTED,
                       bg=BG, selectcolor=PANEL, activebackground=BG,
                       activeforeground=INK, font=("Segoe UI", 9),
                       command=lambda: self.hud.attributes(
                           "-topmost", self.topmost.get())).pack(side="right")
        self.hud.attributes("-topmost", True)
        header.bind("<ButtonPress-1>", self._drag_start)
        header.bind("<B1-Motion>", self._drag_move)

        self.canvas = tk.Canvas(self.hud, width=COMPACT_W, height=104, bg=BG,
                                highlightthickness=0)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Button-1>", lambda _e: self._orb_clicked())

        self.status = tk.Label(self.hud, text="● IDLE — ready", fg=MUTED, bg=BG,
                               font=("Segoe UI", 9, "bold"))
        self.status.pack()
        self.voice_status = tk.Label(self.hud, text=self.speaker.status,
                                     fg=MUTED, bg=BG, font=("Segoe UI", 8))
        self.voice_status.pack()
        self.listen_status = tk.Label(self.hud, text="Listening…", fg=MUTED,
                                      bg=BG, font=("Segoe UI", 8))
        self.listen_status.pack()

        chips = tk.Frame(self.hud, bg=BG)
        self.chips = chips  # packed only when expanded
        for chip in CHIPS:
            tk.Button(chips, text=chip, command=lambda c=chip: self._submit(c),
                      bg=PANEL, fg=INK, activebackground="#16213f",
                      activeforeground=INK, relief="flat", bd=0, cursor="hand2",
                      font=("Segoe UI", 9), padx=10, pady=5).pack(
                          side="left", padx=3, pady=2)

        self.transcript = tk.Text(self.hud, bg=PANEL, fg=INK, relief="flat",
                                  wrap="word", font=("Segoe UI", 11),
                                  padx=14, pady=10, state="disabled",
                                  insertbackground=INK)
        # Transcript exists from the start but stays hidden until the
        # user asks to see text ("show text" / expand / long answer).
        self.transcript.tag_configure("you", foreground="#7dd3fc", spacing1=8)
        self.transcript.tag_configure("ma", foreground=INK, spacing1=8)
        self.transcript.tag_configure("sys", foreground="#fbbf24", spacing1=8)

        bar = tk.Frame(self.hud, bg=BG)
        self.bar = bar
        bar.pack(fill="x", padx=10, pady=(6, 10))
        self.entry = tk.Entry(bar, bg=PANEL, fg=INK, relief="flat",
                              font=("Segoe UI", 12), insertbackground=INK)
        self.entry.pack(side="left", fill="x", expand=True, ipady=9, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self._submit())
        tk.Button(bar, text="🎙", command=self._mic_pressed, bg="#0e7490",
                  fg="white", activebackground="#0891b2", relief="flat", bd=0,
                  cursor="hand2", font=("Segoe UI", 13),
                  padx=12, pady=4).pack(side="left", padx=(0, 8))
        tk.Button(bar, text="Send", command=lambda: self._submit(), bg="#155eef",
                  fg="white", activebackground="#2e6bff", relief="flat", bd=0,
                  cursor="hand2", font=("Segoe UI", 11, "bold"),
                  padx=16, pady=6).pack(side="left")

    def _drag_start(self, event: tk.Event) -> None:
        self._drag = (event.x_root - self.hud.winfo_x(),
                      event.y_root - self.hud.winfo_y())

    def _drag_move(self, event: tk.Event) -> None:
        dx, dy = self._drag
        self.hud.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")
        self._save_position()

    # -- compact <-> expanded (text on demand) ------------------------------
    def _position_file(self):
        return self.assistant.settings.data_dir / "hud_position.json"

    def _load_position(self, sw: int, sh: int) -> tuple[int, int]:
        try:
            data = json.loads(self._position_file().read_text(encoding="utf-8"))
            x = max(0, min(int(data["x"]), sw - COMPACT_W))
            y = max(0, min(int(data["y"]), sh - COMPACT_H))
            return x, y
        except Exception:
            return sw - COMPACT_W - 24, max(24, sh - COMPACT_H - 64)

    def _save_position(self) -> None:
        try:
            path = self._position_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(
                {"x": self.hud.winfo_x(), "y": self.hud.winfo_y()}),
                encoding="utf-8")
        except Exception:
            pass

    def _set_expanded(self, expanded: bool, animate: bool = True) -> None:
        """Compact orb card <-> full text panel, anchored bottom-right."""
        if expanded == self.expanded and animate:
            return
        self.expanded = expanded
        if expanded:
            self.chips.pack(fill="x", padx=14, pady=8, before=self.bar)
            self.transcript.pack(fill="both", expand=True, padx=14,
                                 pady=(0, 8), before=self.bar)
            self.canvas.configure(height=268)
            self.expand_button.configure(text="⤡ Hide")
            target_w, target_h = HUD_W, HUD_H
        else:
            self.chips.pack_forget()
            self.transcript.pack_forget()
            self.canvas.configure(height=104)
            self.expand_button.configure(text="⤢ Text")
            target_w, target_h = COMPACT_W, COMPACT_H
        # Anchor the bottom-right corner so it grows up/left, not off-screen.
        right = self.hud.winfo_x() + self.hud.winfo_width()
        bottom = self.hud.winfo_y() + self.hud.winfo_height()
        x = max(0, right - target_w)
        y = max(0, bottom - target_h)
        if not animate or self.hud.state() == "withdrawn":
            self.hud.geometry(f"{target_w}x{target_h}+{x}+{y}")
            return
        start_w, start_h = self.hud.winfo_width(), self.hud.winfo_height()
        steps = 10

        def step(i: int = 0) -> None:
            frac = (i + 1) / steps
            ease = 1 - (1 - frac) ** 3
            w = int(start_w + (target_w - start_w) * ease)
            h = int(start_h + (target_h - start_h) * ease)
            self.hud.geometry(f"{w}x{h}+{max(0, right - w)}+{max(0, bottom - h)}")
            if i + 1 < steps:
                self.root.after(16, step, i + 1)
            else:
                self._save_position()

        step()

    # -- mini orb interaction -------------------------------------------------
    def _mini_press(self, event: tk.Event) -> None:
        self._mini_origin = (event.x_root, event.y_root,
                             self.root.winfo_x(), self.root.winfo_y())
        self._mini_moved = False

    def _mini_drag(self, event: tk.Event) -> None:
        ox, oy, wx, wy = self._mini_origin
        if abs(event.x_root - ox) + abs(event.y_root - oy) > 5:
            self._mini_moved = True
        self.root.geometry(f"+{wx + event.x_root - ox}+{wy + event.y_root - oy}")

    def _mini_release(self, _event: tk.Event) -> None:
        if not self._mini_moved:  # a click, not a drag
            if self.speaker.is_speaking:
                self._stop_speaking("stop (orb click)")
            else:
                self._summon()

    def _mini_menu(self, event: tk.Event) -> None:
        menu = tk.Menu(self.root, tearoff=0, bg=PANEL, fg=INK,
                       activebackground="#16213f", activeforeground=INK)
        menu.add_command(label="Open", command=self._summon)
        menu.add_command(label="Sleep", command=self._sleep)
        menu.add_checkbutton(label="Voice", variable=tk.BooleanVar(value=self.voice_on),
                             command=self._toggle_voice)
        menu.add_separator()
        menu.add_command(label="Exit", command=self._exit)
        menu.tk_popup(event.x_root, event.y_root)

    def _voice_status_changed(self, status: str) -> None:
        self.voice_status.configure(
            text=status,
            fg="#34d399" if status.startswith("Voice: on")
            else "#f87171" if status.startswith("Voice: OFF") else MUTED)
        if "could not start" in status and not self._voice_warned:
            self._voice_warned = True
            self._say("Ma", "I cannot speak out loud yet — " + status +
                      " You can also test in a terminal: "
                      "python -m ma --voice-test")

    def _toggle_voice(self) -> None:
        self.voice_on = not self.voice_on
        self.speaker.enabled = self.voice_on
        if self.voice_on:
            self._voice_warned = False
            self.speaker.start()  # retries the whole fallback chain
            self._start_voice_loop()
            self._say("Ma", "Voice on. Call Ma or Jarvis.")
            self.speaker.say("Voice on.")
        else:
            self.speaker.interrupt()
            self.listen_status.configure(text="Listening: off (voice toggled off)",
                                         fg=MUTED)
            self._say("Ma", "Voice off. Click the orb or type to talk to me.")

    def _toggle(self) -> None:
        if self.presence.awake:
            self._sleep()
        else:
            self._summon()

    # -- presence: summon / sleep with animation -------------------------------
    def _summon(self, greet: bool = False) -> None:
        self.presence.summon()
        if self._animating:
            return
        if self.expanded:  # every summon starts compact; text on demand
            self._set_expanded(False, animate=False)
        self._set_state("listening" if self._voice_active() else "idle")
        self.hud.deiconify()
        self.hud.lift()
        self.hud.focus_force()
        self.entry.focus_set()
        self._animate_in()
        if greet:
            name = self.assistant.settings.user_name
            text = f"Yes{', ' + name if name else ''}? I am listening."
            self._say("Ma", text)
            self.speaker.say(text)
        if self.voice_on and not self.listener.available and not self._no_mic_warned:
            self._no_mic_warned = True
            self._say("Ma", "Voice input is not installed yet, so I cannot hear "
                            "wake calls. Run: pip install -r "
                            "requirements-voice.txt — clicking the orb and "
                            "typing work fully meanwhile.")

    def _sleep(self) -> None:
        self._save_position()
        self.presence.sleep()
        self._set_state("asleep")
        if self.hud.state() != "withdrawn":
            self._animate_out()

    def _animate_in(self) -> None:
        """Smooth fade + slight scale-up (Tkinter-feasible approximation)."""
        self._animating = True
        x, y = self.hud.winfo_x(), self.hud.winfo_y()
        target_w = HUD_W if self.expanded else COMPACT_W
        target_h = HUD_H if self.expanded else COMPACT_H
        steps = 10

        def step(i: int = 0) -> None:
            frac = (i + 1) / steps
            ease = 1 - (1 - frac) ** 3
            w = int(target_w * (0.92 + 0.08 * ease))
            h = int(target_h * (0.92 + 0.08 * ease))
            self.hud.geometry(f"{w}x{h}+{x + (target_w - w) // 2}+{y + (target_h - h) // 2}")
            try:
                self.hud.attributes("-alpha", ease)
            except tk.TclError:
                pass
            if i + 1 < steps:
                self.root.after(16, step, i + 1)
            else:
                self.hud.geometry(f"{target_w}x{target_h}+{x}+{y}")
                self._animating = False

        step()

    def _animate_out(self) -> None:
        self._animating = True
        steps = 8

        def step(i: int = 0) -> None:
            frac = (i + 1) / steps
            try:
                self.hud.attributes("-alpha", 1 - frac)
            except tk.TclError:
                pass
            if i + 1 < steps:
                self.root.after(16, step, i + 1)
            else:
                self.hud.withdraw()
                try:
                    self.hud.attributes("-alpha", 1.0)
                except tk.TclError:
                    pass
                self._animating = False

        step()

    def _exit(self) -> None:
        if self._exiting:
            return
        self._exiting = True
        self._voice_stop.set()
        if self._voice_supervisor:
            self._voice_supervisor.stop()
        self.root.after(150, self.root.destroy)

    # -- background voice loop (exactly one) -----------------------------------
    def _voice_active(self) -> bool:
        return bool(self.voice_on and self.listener.available)

    def _start_voice_loop(self) -> None:
        if not self._voice_active():
            self.listen_status.configure(
                text="Listening: OFF (mic/voice package missing)",
                fg="#f87171")
            return
        if self._voice_supervisor is None:
            self._voice_supervisor = VoiceLoopSupervisor(
                self._voice_step,
                status_callback=lambda status: self._events.put(
                    ("listen_status", status, "")),
                heartbeat_timeout=25.0)
        self._voice_stop.clear()
        self._voice_supervisor.start()  # watchdog restarts it if it hangs

    def _voice_step(self, beat) -> bool:
        """One supervised listen cycle. Must heartbeat and never raise
        fatally — the supervisor catches, logs, backs off and restarts."""
        beat()
        if not self.voice_on:
            self.listen_status_text = "Listening: off (voice toggled off)"
            time.sleep(0.3)
            beat()
            return True
        if self.speaker.is_speaking:
            # Mid-speech: continuous energy barge-in, mic stays OPEN.
            # Shouting "stop" cuts Ma off instantly, no recognition wait.
            if self.listener.watch_for_stop(
                    lambda: self.speaker.is_speaking,
                    on_stop=self.speaker.interrupt, beat=beat):
                self._events.put(("stop_speaking", "stop", ""))
            return True
        # Awake (incl. while a song plays: pause/mute/next/stop) or
        # asleep (wake phrases only, enforced by PresenceController).
        heard = self.listener.listen(timeout=4.0, phrase_limit=16.0,
                                     retry=False)
        beat()
        if heard and not self._voice_stop.is_set():
            self._events.put(("heard", heard, ""))
        return True

    def _mic_pressed(self) -> None:
        if not self.listener.available:
            self._say("Ma", "Voice input is not installed yet. Run: "
                            "pip install -r requirements-voice.txt — "
                            "typing works fully meanwhile.")
            return
        self.voice_on = True
        self.speaker.enabled = True
        self.speaker.start()
        self.speaker.interrupt()  # barge-in
        self._set_state("listening")
        self._start_voice_loop()

    # -- orb animation -------------------------------------------------------
    def _tick(self) -> None:
        self._draw_orb(self.mini_canvas, MINI / 2, MINI / 2, 0.42)
        if self.hud.state() != "withdrawn":
            w = max(self.canvas.winfo_width(), 200)
            h = max(self.canvas.winfo_height(), 100)
            self._draw_orb(self.canvas, w / 2, h / 2,
                           1.0 if self.expanded else 0.52)
        self.root.after(16, self._tick)  # ~60 fps

    def _draw_orb(self, c: tk.Canvas, cx: float, cy: float, scale: float) -> None:
        """Realistic arc reactor: layered metal rings, copper-coil segments,
        tick marks, rotating segmented rings, energy arcs, glowing core.
        State-reactive: asleep dim, idle breathe, listening ripple,
        thinking fast spin, speaking pulse."""
        c.delete("orb")
        t = time.time() - self._start
        color = STATE_COLORS[self.state]
        speed = {"asleep": 0.12, "idle": 0.35, "listening": 1.4,
                 "thinking": 3.0, "speaking": 1.2}[self.state]
        if self.state == "speaking":
            pulse = 1 + 0.045 * math.sin(t * 9) + 0.03 * math.sin(t * 23)
        elif self.state == "listening":
            pulse = 1 + 0.05 * math.sin(t * 5)
        else:
            pulse = 1 + 0.025 * math.sin(t * 1.6)

        def ring(r, outline, width=1, fill=""):
            rr = r * pulse * scale
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, outline=outline,
                          width=max(1, round(width * scale)), fill=fill, tags="orb")

        def arc(r, start, extent, outline, width=2):
            rr = r * pulse * scale
            c.create_arc(cx - rr, cy - rr, cx + rr, cy + rr, start=start,
                         extent=extent, style="arc", outline=outline,
                         width=max(1, round(width * scale)), tags="orb")

        def pt(r, a):
            return (cx + r * pulse * scale * math.cos(a),
                    cy + r * pulse * scale * math.sin(a))

        for r, shade in ((118, "#0a1626"), (108, "#0c1d33"), (99, "#0e2745")):
            ring(r, shade, width=10)
        ring(94, "#2b3a52", width=7)
        ring(94, "#54677f", width=1)
        ring(89, "#1a2436", width=3)
        for i in range(12):
            x, y = pt(94, math.radians(i * 30))
            b = 2.4 * scale
            c.create_oval(x - b, y - b, x + b, y + b,
                          fill="#8fa5bf", outline="#22304a", tags="orb")
        for i in range(60):
            a = math.radians(i * 6)
            x1, y1 = pt(83, a)
            x2, y2 = pt(87 if i % 5 else 89, a)
            c.create_line(x1, y1, x2, y2,
                          fill=color if i % 5 == 0 else "#33506e", width=1, tags="orb")
        for radius, segments, direction, width in ((78, 6, 1, 5), (68, 8, -1, 4)):
            offset = (t * 45 * speed * direction) % 360
            span = 360 / segments
            for i in range(segments):
                arc(radius, offset + i * span, span * 0.62, color, width=width)
                arc(radius, offset + i * span, span * 0.62, "#dff6ff", width=1)
        coil_offset = (t * 12 * speed) % 360
        for i in range(10):
            a0 = math.radians(coil_offset + i * 36)
            for r_in, r_out, shade in ((46, 60, "#7c4a21"), (48, 58, "#b87333")):
                pts = []
                for da, r in ((-0.16, r_in), (0.16, r_in), (0.20, r_out), (-0.20, r_out)):
                    pts += list(pt(r, a0 + da))
                c.create_polygon(pts, fill=shade, outline="#3a2410", tags="orb")
            x1, y1 = pt(46, a0)
            x2, y2 = pt(60, a0)
            c.create_line(x1, y1, x2, y2, fill=color,
                          width=max(1, round(2 * scale)), tags="orb")
        ring(62, "#2b3a52", width=2)
        ring(44, "#2b3a52", width=3)
        if self.state == "listening":
            for k in range(3):
                phase = (t * 0.9 + k / 3) % 1.0
                ring(96 + phase * 26, color, width=max(1, int(3 * (1 - phase))))
        if self.state in ("thinking", "speaking", "listening"):
            for i in range(6):
                a = t * speed * 2.4 + i * math.tau / 6
                wobble = 4 * math.sin(t * 17 + i * 2.1)
                x1, y1 = pt(44, a)
                xm, ym = pt(36 + wobble, a + 0.18)
                x2, y2 = pt(27, a)
                c.create_line(x1, y1, xm, ym, x2, y2, fill="#e0f7ff",
                              width=max(1, round(1.4 * scale)), smooth=True, tags="orb")
        core_shade = color if self.state != "asleep" else "#1d3a4d"
        for r, shade in ((40, "#123a5c"), (34, core_shade), (27, "#a5ecff"),
                         (19, "#e8fbff")):
            ring(r, "", fill=shade if self.state != "asleep" or r < 30 else "#274b63")
        core = 12 * pulse * scale * (1 + (0.18 * math.sin(t * 11)
                                          if self.state == "speaking" else 0))
        c.create_oval(cx - core, cy - core, cx + core, cy + core,
                      fill="#ffffff" if self.state != "asleep" else "#9fc6dd",
                      outline="", tags="orb")
        if self.state not in ("idle", "asleep"):
            for i in range(12):
                a = t * speed * 1.8 + i * math.tau / 12
                r = 72 + 7 * math.sin(t * 4 + i * 1.7)
                x, y = pt(r, a)
                s = max(1.2, 2 * scale)
                c.create_oval(x - s, y - s, x + s, y + s, fill="#dff6ff",
                              outline="", tags="orb")

    def _set_state(self, state: str) -> None:
        if not self.presence.awake and state != "asleep":
            state = "asleep" if state == "idle" else state
        self.state = state
        labels = {"asleep": "● ASLEEP — call Ma or Jarvis",
                  "idle": "● IDLE — ready",
                  "listening": "● LISTENING — say a command, or sleep",
                  "thinking": "● THINKING — working on it",
                  "speaking": "● SPEAKING"}
        self.status.configure(text=labels[state], fg=STATE_COLORS[state])

    # -- conversation ---------------------------------------------------------
    def _say(self, who: str, text: str) -> None:
        tag = "you" if who == "You" else "sys" if who == "⏰" else "ma"
        self.transcript.configure(state="normal")
        self.transcript.insert("end", f"{who}: {text}\n", tag)
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def _orb_clicked(self) -> None:
        if self.speaker.is_speaking:
            self._stop_speaking("stop (orb click)")

    def _stop_speaking(self, heard: str = "stop") -> None:
        self.speaker.interrupt()
        self._say("You", heard)
        self._say("Ma", "Stopped.")
        self._set_state("listening" if self._voice_active() else "idle")

    def _submit(self, preset: str | None = None) -> None:
        text = (preset or self.entry.get()).strip()
        if not text:
            return
        self.entry.delete(0, "end")
        if is_stop_command(text) or text.lower().strip(" .!") == "stop":
            self._stop_speaking(text)
            return
        self.presence.awake = True
        self._say("You", text)
        self._set_state("thinking")
        threading.Thread(target=self._work, args=(text,), daemon=True).start()

    def _work(self, text: str) -> None:
        reply = self.assistant.handle(text)
        self._events.put(("reply", reply.text, reply.action))
        if reply.action == "stop_speaking":
            self.speaker.interrupt()
        elif reply.action != "hide":
            self.speaker.say(reply.spoken)
        else:
            self.speaker.say("Going to sleep.")
        if reply.exit:
            self._events.put(("exit", "", ""))

    def _handle_heard(self, heard: str) -> None:
        # Show what was heard briefly in the compact status line.
        self.listen_status.configure(text=f"Heard: {heard[:60]}",
                                     fg="#7dd3fc")
        decision = self.presence.feed(heard, source="voice")
        if decision.action == "ignore":
            return  # asleep: background talk, or debounced repeat wake
        if decision.action == "exit":
            self._say("You", heard)
            self._say("Ma", "Shutting down. Goodbye.")
            self.speaker.say("Shutting down. Goodbye.")
            self._exit()
            return
        if decision.action == "hide":
            self._say("You", heard)
            self._say("Ma", "Going to sleep. Call Ma or Jarvis when you need me.")
            self.speaker.say("Going to sleep.")
            self._sleep()
            return
        if decision.action == "confirm_exit":
            self._summon()
            self._submit(heard)
            return
        if decision.action == "summon":
            self._summon(greet=not decision.command)
            if decision.command:
                self._say("You", heard)
                self._set_state("thinking")
                threading.Thread(target=self._work, args=(decision.command,),
                                 daemon=True).start()
            return
        # Plain command while awake.
        self._say("You", heard)
        self._set_state("thinking")
        threading.Thread(target=self._work, args=(decision.command,),
                         daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                kind, payload, action = self._events.get_nowait()
                if kind == "reply":
                    self._say("Ma", payload)
                    if action == "show_text" or \
                            answers.looks_like_text_panel(payload):
                        self._set_expanded(True)
                    elif action == "hide_text":
                        self._set_expanded(False)
                    if action == "hide":
                        self.root.after(900, self._sleep)
                    elif action == "summon":
                        self._summon()
                    elif self.state == "thinking":
                        self._set_state("listening" if self._voice_active() else "idle")
                elif kind == "reminder":
                    self._summon()  # reminders come to you, even from sleep
                    self._say("⏰", payload)
                    self.speaker.say(payload)
                elif kind == "state":
                    if payload == "speaking":
                        self._set_state("speaking")
                    elif self.presence.awake:
                        self._set_state("listening" if self._voice_active() else "idle")
                    else:
                        self._set_state("asleep")
                elif kind == "voice_status":
                    self._voice_status_changed(payload)
                elif kind == "listen_status":
                    self.listen_status.configure(
                        text=payload,
                        fg="#34d399" if payload.startswith("Listening…")
                        else "#fbbf24")
                elif kind == "stop_speaking":
                    self._stop_speaking(payload)
                elif kind == "heard":
                    self._handle_heard(payload)
                elif kind == "exit":
                    self.root.after(1400, self._exit)
        except queue.Empty:
            pass
        self.root.after(60, self._poll)

    def run(self) -> int:
        self.root.mainloop()
        self._voice_stop.set()
        if self._voice_supervisor:
            self._voice_supervisor.stop()
        self.assistant.stop_scheduler()
        self.speaker.stop()
        return 0


def run_hud(assistant: Assistant, speaker: Speaker) -> int:
    return Hud(assistant, speaker).run()
