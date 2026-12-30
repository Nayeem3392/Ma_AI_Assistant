"""Jarvis HUD: dark glass window, animated arc-reactor orb, chat, quick chips.

States drive the orb: idle (cyan, slow pulse), listening (green, fast rings),
thinking (violet spin), speaking (amber waves). All brain/voice work runs on
worker threads; the UI thread only draws, so it never freezes.
"""
from __future__ import annotations

import math
import queue
import threading
import time
import tkinter as tk
from tkinter import font as tkfont

from .brain import Assistant
from .voice import Listener, Speaker

BG = "#05070f"
PANEL = "#0b1020"
INK = "#e8f4ff"
MUTED = "#7d93b2"
STATE_COLORS = {"idle": "#22d3ee", "listening": "#34d399",
                "thinking": "#a78bfa", "speaking": "#fbbf24"}
CHIPS = ["What time is it?", "Weather", "Tell me a joke", "System info",
         "Show my todos", "Help"]


class Hud:
    def __init__(self, assistant: Assistant, speaker: Speaker):
        self.assistant = assistant
        self.speaker = speaker
        self.listener = Listener(language=assistant.settings.stt_language)
        self.state = "idle"
        self._events: queue.Queue[tuple[str, str]] = queue.Queue()
        self._start = time.time()

        self.root = tk.Tk()
        self.root.title("Ma — AI Assistant")
        self.root.geometry("460x720")
        self.root.minsize(380, 560)
        self.root.configure(bg=BG)
        self._build()
        self.assistant.on_reminder = lambda msg: self._events.put(("reminder", msg))
        self.assistant.start_scheduler()
        self.speaker.on_speaking = lambda on: self._events.put(
            ("state", "speaking" if on else "idle"))
        self._say("Ma", "Online and ready. Type below, tap a chip, or press the mic "
                        "and say hey ma.")
        self.root.after(16, self._tick)
        self.root.after(60, self._poll)

    # -- layout ------------------------------------------------------------
    def _build(self) -> None:
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=16, pady=(12, 0))
        title_font = tkfont.Font(family="Segoe UI", size=20, weight="bold")
        tk.Label(header, text="MA", font=title_font, fg=INK, bg=BG).pack(side="left")
        tk.Label(header, text="  AI ASSISTANT", font=("Segoe UI", 9),
                 fg=MUTED, bg=BG).pack(side="left", pady=(8, 0))
        self.topmost = tk.BooleanVar(value=False)
        tk.Checkbutton(header, text="On top", variable=self.topmost, fg=MUTED,
                       bg=BG, selectcolor=PANEL, activebackground=BG,
                       activeforeground=INK, font=("Segoe UI", 9),
                       command=lambda: self.root.attributes(
                           "-topmost", self.topmost.get())).pack(side="right")
        # Drag the window by its header.
        for widget in (header,):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

        self.canvas = tk.Canvas(self.root, width=460, height=268, bg=BG,
                                highlightthickness=0)
        self.canvas.pack(fill="x")

        self.status = tk.Label(self.root, text="● IDLE — ready", fg=MUTED, bg=BG,
                               font=("Segoe UI", 9, "bold"))
        self.status.pack()

        chips = tk.Frame(self.root, bg=BG)
        chips.pack(fill="x", padx=14, pady=8)
        for chip in CHIPS:
            tk.Button(chips, text=chip, command=lambda c=chip: self._submit(c),
                      bg=PANEL, fg=INK, activebackground="#16213f",
                      activeforeground=INK, relief="flat", bd=0, cursor="hand2",
                      font=("Segoe UI", 9), padx=10, pady=5).pack(
                          side="left", padx=3, pady=2)

        self.transcript = tk.Text(self.root, bg=PANEL, fg=INK, relief="flat",
                                  wrap="word", font=("Segoe UI", 11),
                                  padx=14, pady=10, state="disabled",
                                  insertbackground=INK)
        self.transcript.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.transcript.tag_configure("you", foreground="#7dd3fc", spacing1=8)
        self.transcript.tag_configure("ma", foreground=INK, spacing1=8)
        self.transcript.tag_configure("sys", foreground="#fbbf24", spacing1=8)

        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=14, pady=(0, 14))
        self.entry = tk.Entry(bar, bg=PANEL, fg=INK, relief="flat",
                              font=("Segoe UI", 12), insertbackground=INK)
        self.entry.pack(side="left", fill="x", expand=True, ipady=9, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self._submit())
        self.entry.focus_set()
        tk.Button(bar, text="🎙", command=self._listen, bg="#0e7490", fg="white",
                  activebackground="#0891b2", relief="flat", bd=0, cursor="hand2",
                  font=("Segoe UI", 13), padx=12, pady=4).pack(side="left", padx=(0, 8))
        tk.Button(bar, text="Send", command=lambda: self._submit(), bg="#155eef",
                  fg="white", activebackground="#2e6bff", relief="flat", bd=0,
                  cursor="hand2", font=("Segoe UI", 11, "bold"),
                  padx=16, pady=6).pack(side="left")

    def _drag_start(self, event: tk.Event) -> None:
        self._drag = (event.x_root - self.root.winfo_x(),
                      event.y_root - self.root.winfo_y())

    def _drag_move(self, event: tk.Event) -> None:
        dx, dy = self._drag
        self.root.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")

    # -- orb animation -------------------------------------------------------
    def _tick(self) -> None:
        """Realistic arc reactor: layered metal rings, copper-coil segments,
        tick marks, rotating segmented rings, energy arcs, glowing core.
        State-reactive: idle breathe, listening ripple, thinking fast spin,
        speaking pulse. Canvas gradients are simulated with layered ovals."""
        c = self.canvas
        c.delete("orb")
        w = max(c.winfo_width(), 200)
        cx, cy = w / 2, 125
        t = time.time() - self._start
        color = STATE_COLORS[self.state]
        speed = {"idle": 0.35, "listening": 1.4, "thinking": 3.0,
                 "speaking": 1.2}[self.state]
        if self.state == "speaking":
            pulse = 1 + 0.045 * math.sin(t * 9) + 0.03 * math.sin(t * 23)
        elif self.state == "listening":
            pulse = 1 + 0.05 * math.sin(t * 5)
        else:
            pulse = 1 + 0.025 * math.sin(t * 1.6)  # idle breathe

        def ring(r, outline, width=1, fill=""):
            rr = r * pulse
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, outline=outline,
                          width=width, fill=fill, tags="orb")

        def arc(r, start, extent, outline, width=2):
            rr = r * pulse
            c.create_arc(cx - rr, cy - rr, cx + rr, cy + rr, start=start,
                         extent=extent, style="arc", outline=outline,
                         width=width, tags="orb")

        # -- ambient glow (layered ovals fake a radial gradient) ----------
        for r, shade in ((118, "#0a1626"), (108, "#0c1d33"), (99, "#0e2745")):
            ring(r, shade, width=10)
        # -- outer metal housing ------------------------------------------
        ring(94, "#2b3a52", width=7)
        ring(94, "#54677f", width=1)
        ring(89, "#1a2436", width=3)
        # housing bolts
        for i in range(12):
            a = math.radians(i * 30)
            x, y = cx + 94 * pulse * math.cos(a), cy + 94 * pulse * math.sin(a)
            c.create_oval(x - 2.4, y - 2.4, x + 2.4, y + 2.4,
                          fill="#8fa5bf", outline="#22304a", tags="orb")
        # tick marks on the housing
        for i in range(60):
            a = math.radians(i * 6)
            r1, r2 = 83, 87 if i % 5 else 89
            c.create_line(cx + r1 * pulse * math.cos(a), cy + r1 * pulse * math.sin(a),
                          cx + r2 * pulse * math.cos(a), cy + r2 * pulse * math.sin(a),
                          fill=color if i % 5 == 0 else "#33506e", width=1, tags="orb")
        # -- rotating segmented energy rings (counter-rotating) ------------
        for radius, segments, direction, width in ((78, 6, 1, 5), (68, 8, -1, 4)):
            offset = (t * 45 * speed * direction) % 360
            span = 360 / segments
            for i in range(segments):
                arc(radius, offset + i * span, span * 0.62, color, width=width)
                arc(radius, offset + i * span, span * 0.62, "#dff6ff", width=1)
        # -- copper coil blocks (the classic 10-coil look) ------------------
        coil_offset = (t * 12 * speed) % 360
        for i in range(10):
            a0 = math.radians(coil_offset + i * 36)
            for r_in, r_out, shade in ((46, 60, "#7c4a21"), (48, 58, "#b87333")):
                pts = []
                for da, r in ((-0.16, r_in), (0.16, r_in), (0.20, r_out), (-0.20, r_out)):
                    pts += [cx + r * pulse * math.cos(a0 + da),
                            cy + r * pulse * math.sin(a0 + da)]
                c.create_polygon(pts, fill=shade, outline="#3a2410", tags="orb")
            # coil glow seam
            x1, y1 = cx + 46 * pulse * math.cos(a0), cy + 46 * pulse * math.sin(a0)
            x2, y2 = cx + 60 * pulse * math.cos(a0), cy + 60 * pulse * math.sin(a0)
            c.create_line(x1, y1, x2, y2, fill=color, width=2, tags="orb")
        ring(62, "#2b3a52", width=2)
        ring(44, "#2b3a52", width=3)
        # -- listening ripples ---------------------------------------------
        if self.state == "listening":
            for k in range(3):
                phase = (t * 0.9 + k / 3) % 1.0
                ring(96 + phase * 26, color, width=max(1, int(3 * (1 - phase))))
        # -- energy arcs crackling between coils and core -------------------
        if self.state in ("thinking", "speaking", "listening"):
            for i in range(6):
                a = t * speed * 2.4 + i * math.tau / 6
                wobble = 4 * math.sin(t * 17 + i * 2.1)
                x1, y1 = cx + 44 * pulse * math.cos(a), cy + 44 * pulse * math.sin(a)
                xm = cx + (36 + wobble) * pulse * math.cos(a + 0.18)
                ym = cy + (36 + wobble) * pulse * math.sin(a + 0.18)
                x2, y2 = cx + 27 * pulse * math.cos(a), cy + 27 * pulse * math.sin(a)
                c.create_line(x1, y1, xm, ym, x2, y2, fill="#e0f7ff",
                              width=1.4, smooth=True, tags="orb")
        # -- glowing core (layered gradient + white-hot centre) -------------
        for r, shade in ((40, "#123a5c"), (34, color), (27, "#a5ecff"), (19, "#e8fbff")):
            ring(r, "", fill=shade)
        core = 12 * pulse * (1 + (0.18 * math.sin(t * 11)
                                  if self.state == "speaking" else 0))
        c.create_oval(cx - core, cy - core, cx + core, cy + core,
                      fill="#ffffff", outline="", tags="orb")
        # orbiting sparks while active
        if self.state != "idle":
            for i in range(12):
                a = t * speed * 1.8 + i * math.tau / 12
                r = 72 + 7 * math.sin(t * 4 + i * 1.7)
                x, y = cx + r * pulse * math.cos(a), cy + r * pulse * math.sin(a)
                c.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#dff6ff",
                              outline="", tags="orb")
        self.root.after(16, self._tick)  # ~60 fps

    def _set_state(self, state: str) -> None:
        self.state = state
        self.status.configure(
            text=f"● {state.upper()}" + {"idle": " — ready", "listening": " — say hey ma",
                                         "thinking": " — working on it",
                                         "speaking": ""}[state],
            fg=STATE_COLORS[state])

    # -- conversation ---------------------------------------------------------
    def _say(self, who: str, text: str) -> None:
        tag = "you" if who == "You" else "sys" if who == "⏰" else "ma"
        self.transcript.configure(state="normal")
        self.transcript.insert("end", f"{who}: {text}\n", tag)
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def _submit(self, preset: str | None = None) -> None:
        text = (preset or self.entry.get()).strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._say("You", text)
        self._set_state("thinking")
        threading.Thread(target=self._work, args=(text,), daemon=True).start()

    def _work(self, text: str) -> None:
        reply = self.assistant.handle(text)
        self._events.put(("reply", reply.text))
        self.speaker.say(reply.text)
        if reply.exit:
            self._events.put(("exit", ""))

    def _listen(self) -> None:
        if not self.listener.available:
            self._say("Ma", "Voice input is not installed yet. Run: "
                            "pip install -r requirements-voice.txt — "
                            "typing works fully meanwhile.")
            return
        self.speaker.interrupt()  # barge-in: stop talking, start listening
        self._set_state("listening")

        def job() -> None:
            heard = self.listener.listen()
            self._events.put(("heard", heard or ""))

        threading.Thread(target=job, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "reply":
                    self._say("Ma", payload)
                    if self.state == "thinking":
                        self._set_state("idle")
                elif kind == "reminder":
                    self._say("⏰", payload)
                    self.speaker.say(payload)
                elif kind == "state":
                    self._set_state(payload)
                elif kind == "heard":
                    self._set_state("idle")
                    if payload:
                        self.entry.delete(0, "end")
                        self.entry.insert(0, payload)
                        self._submit()
                    else:
                        self._say("Ma", "I did not catch that. Try again, a bit closer "
                                        "to the mic.")
                elif kind == "exit":
                    self.root.after(1200, self.root.destroy)
        except queue.Empty:
            pass
        self.root.after(60, self._poll)

    def run(self) -> int:
        self.root.mainloop()
        self.assistant.stop_scheduler()
        self.speaker.stop()
        return 0


def run_hud(assistant: Assistant, speaker: Speaker) -> int:
    return Hud(assistant, speaker).run()
