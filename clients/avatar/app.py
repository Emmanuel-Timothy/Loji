"""Avatar window: Loji's face + chat, talking to the core's POST /chat.

State flow:  idle -> listening (you type) -> thinking (request sent)
             -> speaking (reply types out, mouth moves, emotion shows)
             -> idle (emotion held a few seconds, then back to neutral).
Long inactivity makes her sleepy; any key or click wakes her.
The + button or Ctrl+V adds files and pictures to the next message.
Talk (or F3) listens to the microphone; the Voice button turns reading out loud on and off, Esc hushes her.
Hands-free (or F4) keeps listening for "Loji" and lets you talk over her.
F1 shows the emotion test panel, F2 (or the button on the picture) switches between the
full-colour and red-line styles, Ctrl+T toggles always-on-top.
"""
from __future__ import annotations

import argparse
import ctypes
import io
import json
import os
import queue
import re
import threading
import time
import tkinter as tk
from dataclasses import dataclass, fields, replace
from pathlib import Path
from tkinter import filedialog
from tkinter import font as tkfont

import yaml

from loji.voice import read_voice_switch, write_voice_switch
from loji.voice.models import model_dir

from .client import CoreError, LojiClient
from .handsfree import READ_ALOUD, HandsFree, after_name, chime, is_stop, read_json, write_json
from .expressions import EXPRESSIONS, STATES
from .renderers import RENDERERS, STYLES, make_renderer
from .voice import Ears, Speaker, encode_wav

ROOT = Path(__file__).resolve().parents[2]
ICON = ROOT / "assets" / "loji.ico"
STYLE_FILE = ROOT / "data" / "avatar.json"  # remembers the style you switched to (git-ignored)
DATA = ROOT / "data"
BG, PANEL, FG, DIM = "#1e1e1e", "#262626", "#e6e6e6", "#8a8a8a"
YOU, ERR, OK = "#7cc4ff", "#ff7b72", "#5fd38d"
MAX_FILES, MAX_FILE = 10, 20 * 1024 * 1024  # the core's limits (loji/attachments.py)
VOWELS = set("aeiouyAEIOUY") | set("āēīōū")


@dataclass
class Settings:
    core_url: str = "http://127.0.0.1:8765"
    session_id: str = "default"
    renderer: str = "anime"
    sprite_dir: str = "assets/avatar/default"
    use_tools: bool | None = None
    topmost: bool = False
    emotion_hold_seconds: float = 10.0
    sleep_after_minutes: float = 5.0
    chars_per_second: float = 45.0
    wake_threshold: float = 0.1     # hands-free: lower = hears "Loji" more easily, but also by mistake
    voice_match: float = 0.5        # hands-free: how alike a voice must be to yours (0 to 1)
    token: str = ""


def load_settings(path: str | Path | None = None) -> Settings:
    p = Path(path) if path else ROOT / "config.yaml"
    if not p.is_absolute():
        p = ROOT / p
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    raw = raw or {}
    av = raw.get("avatar") or {}
    srv = raw.get("server") or {}
    s = Settings()
    if srv:  # default to wherever the core listens
        s.core_url = f"http://{srv.get('host', '127.0.0.1')}:{srv.get('port', 8765)}"
    names = {f.name for f in fields(Settings)}
    return replace(s, **{k: v for k, v in av.items() if k in names and v is not None})


def saved_style(path: Path = STYLE_FILE) -> str | None:
    try:
        style = json.loads(path.read_text(encoding="utf-8")).get("style")
    except (OSError, ValueError, AttributeError):
        return None
    return style if style in STYLES else None


def save_style(style: str, path: Path = STYLE_FILE) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"style": style}), encoding="utf-8")
    except OSError:
        pass  # not worth interrupting a chat for


def set_icon(window: tk.Tk | tk.Toplevel, app_id: str) -> None:
    """The red star, on the window and on its own taskbar button."""
    if os.name != "nt" or not ICON.exists():
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        window.iconbitmap(default=str(ICON))
    except (AttributeError, OSError, tk.TclError):
        pass  # only looks


def with_names(text: str, names: list[str]) -> str:
    return "\n".join(filter(None, [f"[{', '.join(names)}]" if names else "", text]))


def clipboard_files() -> list[tuple[str, bytes | Path]]:
    """A copied picture or files copied in Explorer; empty when the clipboard holds text."""
    try:
        from PIL import ImageGrab
        clip = ImageGrab.grabclipboard()
    except (ImportError, NotImplementedError, OSError):   # no Pillow, or Linux without a clipboard tool
        return []
    if isinstance(clip, list):
        return [(Path(p).name, Path(p)) for p in clip if Path(p).is_file()]
    if clip is None:
        return []
    out = io.BytesIO()
    clip.save(out, "PNG")
    return [(f"pasted {time.strftime('%H.%M.%S')}.png", out.getvalue())]


class AvatarApp:
    def __init__(self, root: tk.Tk, settings: Settings, client: LojiClient | None = None,
                 style_file: Path = STYLE_FILE, data_dir: Path = DATA):
        self.root, self.cfg, self.style_file = root, settings, style_file
        self.voice_file = data_dir / "voice.json"
        self.voice_on = read_voice_switch(self.voice_file)
        self.voice_ready = False
        self.voice_offered = False              # the download size was shown, the next click starts it
        self.next_install_check: float | None = None
        self.seen_style = saved_style(style_file)
        self.next_style_check = 0.0
        self.renderers: dict = {}
        self.renderer = None
        self.client = client or LojiClient(settings.core_url, settings.session_id, settings.token)
        self.results: queue.Queue = queue.Queue()
        self.speaker = Speaker(self.client, lambda text: self.results.put((self._sys, text)))
        self.ears = Ears(model_dir(data_dir / "voice", "vad") / "silero_vad.onnx")
        self.hands_file = data_dir / "handsfree.json"
        self.hands_wanted = read_json(self.hands_file).get("on") is True
        self.hands_ready = False                # its two models are there
        self.offer_handsfree = False            # the download was asked for by the hands-free button
        self.checking = False                   # something overheard is being checked for her name
        self.lesson: list | None = None         # recordings while she learns your voice
        self.hands = HandsFree(data_dir / "voice", data_dir, self.speaker,
                               lambda kind, value: self.results.put((lambda v: self._on_hands(kind, v), value)),
                               lambda: not self.busy and self.lesson is None,
                               settings.wake_threshold, settings.voice_match)
        self.busy = False
        self.pending: dict | None = None
        self.files: list[tuple[str, bytes | Path]] = []   # attached to the next message
        self.speech: list[str] = []
        self.speech_budget = 0.0
        self.talk = 0.0
        self.emotion = "neutral"
        self.state = "idle"
        self.emotion_until = 0.0
        self.listen_until = 0.0
        self.last_activity = time.monotonic()
        self.asleep = False
        self.last_tick = time.monotonic()
        self._build()
        self.set_state("idle")
        self.root.after(50, self._loop)
        self._background(self._startup, self._on_startup)

    # -- UI ------------------------------------------------------------------
    def _build(self) -> None:
        r = self.root
        r.title("Loji")
        r.configure(bg=BG)
        r.geometry("500x780")
        r.minsize(420, 640)
        r.attributes("-topmost", bool(self.cfg.topmost))
        base = tkfont.nametofont("TkDefaultFont").actual("family")
        self.font = (base, 10)

        self.stage = tk.Frame(r, bg=BG, width=480, height=340)
        self.stage.pack(pady=(10, 0))
        self.style_btn = tk.Button(self.stage, command=self.switch_style, bg="#1a0a0d", fg="#ff6a5e",
                                   activebackground="#3a1016", activeforeground="#ffb3aa", relief="flat",
                                   bd=0, padx=8, pady=3, font=(base, 9), cursor="hand2", takefocus=0)
        self.voice_btn = tk.Button(self.stage, command=self.toggle_voice, bg="#1a0a0d", fg="#ff6a5e",
                                   activebackground="#3a1016", activeforeground="#ffb3aa", relief="flat",
                                   bd=0, padx=8, pady=3, font=(base, 9), cursor="hand2", takefocus=0)
        self.hands_btn, self.me_btn = (
            tk.Button(self.stage, command=cmd, bg="#1a0a0d", fg="#ff6a5e", activebackground="#3a1016",
                      activeforeground="#ffb3aa", relief="flat", bd=0, padx=8, pady=3, font=(base, 9), cursor="hand2",
                      takefocus=0) for cmd in (self.toggle_hands, self.teach_voice))
        self._show_voice()
        style_error = None
        try:
            self._show_renderer(self.cfg.renderer)
        except RuntimeError as e:   # Pillow missing: the plain face still works
            style_error = str(e)
            self._show_renderer("face")

        self.status = tk.Label(r, text="", bg=BG, fg=DIM, font=(base, 9))
        self.status.pack()
        self.mood = tk.Label(r, text="", bg=BG, fg=FG, font=(base, 13))
        self.mood.pack(pady=(2, 6))

        box = tk.Frame(r, bg=PANEL)
        box.pack(fill="both", expand=True, padx=12)
        self.log = tk.Text(box, wrap="word", bg=PANEL, fg=FG, insertbackground=FG, relief="flat",
                           font=self.font, padx=10, pady=8, height=10, state="disabled")
        sb = tk.Scrollbar(box, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("you", foreground=YOU, spacing1=6)
        self.log.tag_configure("loji", foreground=FG, spacing1=6)
        self.log.tag_configure("name", font=(base, 10, "bold"))
        self.log.tag_configure("sys", foreground=DIM, font=(base, 9, "italic"), spacing1=6)
        self.log.tag_configure("err", foreground=ERR, spacing1=6)
        self.log.tag_configure("old", foreground=DIM)
        if style_error:
            self._sys(style_error)

        self.pending_bar = tk.Frame(r, bg="#3a2f1e")
        self.pending_label = tk.Label(self.pending_bar, text="", bg="#3a2f1e", fg="#ffd27a",
                                      justify="left", wraplength=300, font=self.font)
        self.pending_label.pack(side="left", padx=8, pady=6, fill="x", expand=True)
        tk.Button(self.pending_bar, text="Deny", command=lambda: self._confirm(False)).pack(
            side="right", padx=(4, 8))
        tk.Button(self.pending_bar, text="Approve", command=lambda: self._confirm(True)).pack(
            side="right")

        row = tk.Frame(r, bg=BG)
        row.pack(fill="x", padx=12, pady=10)
        self.attach_btn = tk.Button(row, text="+", width=3, command=self.choose_files)
        self.attach_btn.pack(side="left", padx=(0, 8))
        self.entry = tk.Entry(row, bg=PANEL, fg=FG, insertbackground=FG, relief="flat",
                              font=(base, 11))
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.send_btn = tk.Button(row, text="Send", width=8, command=self.send)
        self.send_btn.pack(side="right", padx=(8, 0))
        self.talk_btn = tk.Button(row, text="Talk", width=8, command=self.listen)
        self.talk_btn.pack(side="right", padx=(8, 0))
        self.entry.bind("<Return>", lambda _e: self.send())
        self.entry.bind("<KeyRelease>", self._on_typing)
        self.entry.bind("<Escape>", lambda _e: self._escape())
        self.entry.bind("<<Paste>>", self._on_paste)
        self.entry.focus_set()

        self.files_bar = tk.Frame(r, bg=BG)   # shown above the entry while files are attached

        self.debug = tk.Frame(r, bg=BG)
        names = list(EXPRESSIONS) + [s for s in STATES]
        for i, name in enumerate(names):
            is_state = i >= len(EXPRESSIONS)
            cmd = (lambda n=name: self.set_state(n)) if is_state else (lambda n=name: self.preview(n))
            tk.Button(self.debug, text=name.capitalize(), command=cmd, font=(base, 8), padx=2, pady=1,
                      fg="#1e4a8a" if is_state else "black").grid(row=i // 7, column=i % 7, padx=1, pady=1,
                                                                       sticky="ew")
        r.bind("<F1>", lambda _e: self._toggle_debug())
        r.bind("<F2>", lambda _e: self.switch_style())
        r.bind("<F3>", lambda _e: self.listen())
        r.bind("<F4>", lambda _e: self.toggle_hands())
        r.bind("<Control-t>", lambda _e: self._toggle_topmost())
        r.bind_all("<Key>", lambda _e: self._activity(), add="+")
        r.bind_all("<Button>", lambda _e: self._activity(), add="+")

    # -- files and pictures ----------------------------------------------------
    def choose_files(self) -> None:
        paths = filedialog.askopenfilenames(parent=self.root, title="Show Loji files or pictures")
        self.add_files([(Path(p).name, Path(p)) for p in paths])
        self.entry.focus_set()

    def _on_paste(self, _event) -> str | None:
        files = clipboard_files()
        if not files:
            return None   # text: let the entry paste it
        self.add_files(files)
        return "break"

    def add_files(self, files: list[tuple[str, bytes | Path]]) -> None:
        for name, data in files:
            try:
                size = len(data) if isinstance(data, bytes) else data.stat().st_size
            except OSError as e:
                self._sys(f"can't open {name} ({e.strerror})")
                continue
            if size > MAX_FILE:
                self._sys(f"{name} is too big. The limit is 20 MB per file.")
            elif len(self.files) >= MAX_FILES:
                self._sys(f"{name} was left out. The limit is {MAX_FILES} files per message.")
            else:
                self.files.append((name, data))
        self._show_files()

    def _show_files(self) -> None:
        for w in self.files_bar.winfo_children():
            w.destroy()
        if not self.files:
            self.files_bar.pack_forget()
            return
        for i, (name, _) in enumerate(self.files):
            short = name if len(name) <= 24 else f"{name[:14]}…{name[-9:]}"
            tk.Button(self.files_bar, text=f"{short}  ×", command=lambda n=i: self._remove_file(n), bg=PANEL, fg=FG,
                      activebackground="#3a3a3a", activeforeground=FG, relief="flat", bd=0, padx=8, pady=3,
                      font=(self.font[0], 9), cursor="hand2", takefocus=0).grid(
                row=i // 2, column=i % 2, padx=(0, 6), pady=(6, 0), sticky="w")
        self.files_bar.pack(fill="x", padx=12, before=self.entry.master)

    def _remove_file(self, index: int) -> None:
        del self.files[index]
        self._show_files()

    # -- style ---------------------------------------------------------------
    def _show_renderer(self, name: str) -> None:
        """Put one renderer on the stage. Each is built once and kept, so switching back is instant."""
        new = self.renderers.get(name)
        if new is None:
            opts = {"bg": BG}
            if name == "sprites":
                folder = Path(self.cfg.sprite_dir)
                opts["sprite_dir"] = str(folder if folder.is_absolute() else ROOT / folder)
            new = self.renderers[name] = make_renderer(name, self.stage, 480, 340, **opts)
            new.widget.bind("<Button-1>", lambda _e: self._poke())
        if self.renderer is not None:
            self.renderer.widget.pack_forget()
        self.renderer, self.style = new, name
        new.set_emotion(self.emotion)
        new.set_state(self.state)
        new.tick(0.1)
        new.widget.pack()
        self.style_btn.configure(text="Colour" if name == "redline" else "Red line")
        self.style_btn.place(relx=1.0, x=-22, y=18, anchor="ne")
        self.style_btn.lift()
        self.voice_btn.place(x=22, y=18, anchor="nw")
        self.voice_btn.lift()
        self._show_hands()

    def switch_style(self) -> None:
        name = STYLES[1] if self.style == STYLES[0] else STYLES[0]
        try:
            self._show_renderer(name)
        except RuntimeError as e:
            self._sys(str(e))
            return
        save_style(name, self.style_file)
        self.seen_style = name

    def follow_style(self) -> None:
        """Pick up a switch made in the control window."""
        name = saved_style(self.style_file)
        if name and name != self.seen_style:
            self.seen_style = name
            if name != self.style:
                try:
                    self._show_renderer(name)
                except RuntimeError as e:
                    self._sys(str(e))

    # -- voice ---------------------------------------------------------------
    def _show_voice(self) -> None:
        self.voice_btn.configure(text="Voice on" if self.voice_on and self.voice_ready else
                                 "Voice off" if self.voice_ready else "Get voice")
        self._show_hands()

    def toggle_voice(self) -> None:
        if not self.voice_ready:
            self._get_voice()
            return
        self.voice_on = not self.voice_on
        if not self.voice_on:
            self.speaker.stop()
        try:
            write_voice_switch(self.voice_file, self.voice_on)
        except OSError:
            pass  # it still counts until the window closes
        self._show_voice()

    def follow_voice(self) -> None:
        """Pick up the switch in the control window."""
        on = read_voice_switch(self.voice_file)
        if on != self.voice_on:
            self.voice_on = on
            if not on:
                self.speaker.stop()
            self._show_voice()

    def _get_voice(self) -> None:
        """First click says how big the download is, the second one starts it."""
        if self.next_install_check is not None:
            return
        if self.voice_offered:
            self._sys("Downloading. You can keep chatting.")
            self.voice_offered = False
            self.next_install_check = 0.0
            self._background(self.client.voice_install, self._on_voice, self._on_voice_error)
        else:
            self._background(lambda: self.client.voice_status(size=True), self._offer_voice, self._on_voice_error)

    def _offer_voice(self, st: dict) -> None:
        if st["installing"] or st["installed"] and (st.get("handsfree", True) or not self.offer_handsfree):
            self._on_voice(st)
            return
        self.voice_offered = True
        mb = st.get("download_mb")
        if st["installed"]:
            self._sys(f"To listen for my name I need one more download{f' of {mb:,} MB' if mb else ''}. "
                      "Press Hands-free again to start.")
            return
        self._sys(f"To speak and listen I need a one-time download{f' of {mb:,} MB' if mb else ''}. "
                  "After that it works offline. Press Get voice again to start.")

    def _on_voice(self, st: dict) -> None:
        was, self.voice_ready = self.voice_ready, st["installed"]
        self.hands_ready = self.voice_ready and st.get("handsfree", False)
        if st["installing"]:
            self.next_install_check = time.monotonic() + 1.0
            self.voice_btn.configure(text=st["progress"] or "Downloading")
            return
        started, self.next_install_check = self.next_install_check is not None, None
        self._show_voice()
        if st["error"] and started:
            self._sys(st["error"] + f". Press {'Hands-free' if self.voice_ready else 'Get voice'} to continue.")
        elif self.voice_ready and not was and started:
            self._sys("My voice is ready. Press Talk or F3 to talk to me.")
        if self.hands_ready and (self.hands_wanted or started and self.offer_handsfree):
            self._start_hands(tell=started)

    def _on_voice_error(self, err: Exception) -> None:
        self.next_install_check = None
        self._show_voice()
        self._sys(str(err))

    def listen(self) -> None:
        """Talk button: start listening, or stop early if already listening."""
        if self.hands.active:                   # it has the microphone already
            if self.talk_btn.cget("text") == "Done":
                self.hands.tell("finish")
            elif self._may_listen():
                self.hands.tell("listen")
                self._show_listening()
            return
        if self.ears.active:
            self.ears.finish()
            return
        if not self.voice_ready:
            self._get_voice()
            return
        if self._may_listen():
            self._show_listening()
            self.ears.start(lambda out: self.results.put((self._on_heard, out)))

    def _may_listen(self) -> bool:
        if self.pending and not self.busy:
            self._sys("Approve or deny the pending action first.")
        return not (self.busy or self.pending or self.lesson is not None)

    def _show_listening(self) -> None:
        self._finish_speech()
        self.speaker.stop()                     # so she doesn't hear herself
        self._activity()
        self.busy = True
        self.send_btn.configure(state="disabled")
        self.talk_btn.configure(text="Done")
        self.set_state("listening")
        self._background(self.client.voice_warm_up, lambda _r: None, lambda _e: None)

    def _stop_listening(self, text: str = "") -> None:
        self.busy = False
        self.send_btn.configure(state="normal")
        self.talk_btn.configure(text="Talk", state="normal")
        self.set_state("idle")
        if text:
            self._sys(text)

    def _on_heard(self, out) -> None:
        if isinstance(out, Exception):
            self._stop_listening(str(out))
        elif out is None:
            self._stop_listening("I didn't hear anything.")
        else:
            self.talk_btn.configure(state="disabled")
            self.set_state("thinking")
            self._background(lambda: self.client.voice_listen(out), self._on_words,
                             lambda e: self._stop_listening(str(e)))

    def _on_words(self, text: str) -> None:
        text = re.sub(r"^\W*[\[(][^\])]*[\])]\W*$", "", text)     # Whisper's "[BLANK_AUDIO]" isn't something you said
        self._stop_listening("" if text else "I couldn't make out any words.")
        if self.hands.active:                   # "Loji, stop": the name isn't part of the question
            rest = after_name(text)
            if rest is not None and not any(c.isalnum() for c in rest):
                self._stop_listening()
                self.hands.tell("wake")         # only her name so far: wait for the question
                return
            text = rest or text
        if text and not (self.hands.active and is_stop(text)):
            self._send_text(text)

    # -- hands-free ------------------------------------------------------------
    def _show_hands(self) -> None:
        if not self.voice_ready or not self.renderer:
            self.hands_btn.place_forget()
            self.me_btn.place_forget()
            return
        on = self.hands.active
        self.hands_btn.configure(text="Hands-free on" if on else "Hands-free off")
        self.hands_btn.place(x=22, y=50, anchor="nw")
        self.hands_btn.lift()
        if on:
            self.me_btn.configure(text=f"Cancel ({len(self.lesson)}/{len(READ_ALOUD)})" if self.lesson is not None else
                                  "Only my voice" if self.hands.knows_me else "Anyone's voice")
            self.me_btn.place(x=22, y=82, anchor="nw")
            self.me_btn.lift()
        else:
            self.me_btn.place_forget()

    def toggle_hands(self) -> None:
        if self.hands.active:
            self._stop_hands()
            self._want_hands(False)
        elif self.hands_ready:
            if self.ears.active:
                self._sys("Finish talking first.")
                return
            self._start_hands(tell=True)
        elif self.voice_ready:
            self.offer_handsfree = True
            self._get_voice()
        else:
            self._get_voice()

    def _want_hands(self, on: bool) -> None:
        self.hands_wanted = on
        try:
            write_json(self.hands_file, {"on": on})
        except OSError:
            pass    # it still counts until the window closes

    def _start_hands(self, tell: bool) -> None:
        self.offer_handsfree = False
        if self.hands.active or self.ears.active:
            return
        self._want_hands(True)
        self.hands.start()
        self._background(self.client.voice_warm_up, lambda _r: None, lambda _e: None)
        self._show_hands()
        if tell:
            self._sys('Hands-free is on. Say "Loji" and what you want, and talk over me any time. '
                      "The microphone stays open, but nothing leaves this PC or is saved."
                      + ("" if self.hands.knows_me else " Press Anyone's voice to make me listen only to you."))

    def _stop_hands(self) -> None:
        self.hands.stop()
        self.lesson = None
        if self.talk_btn.cget("text") == "Done":
            self._stop_listening()
        self._show_hands()

    def _on_hands(self, kind: str, value) -> None:
        if kind == "error":
            self._stop_hands()
            self._sys(f"{value}. Hands-free is off now.")
        elif not self.hands.active:
            return
        elif self.lesson is not None:
            self._on_lesson(kind, value)
        elif kind == "woken":
            if self._may_listen():
                self._show_listening()
            elif self.talk_btn.cget("text") != "Done":
                self.hands.tell("cancel")       # a typed message was quicker
        elif kind == "maybe stop":
            wav = encode_wav(value)
            self._background(lambda: self.client.voice_listen(wav), self._on_maybe_stop,
                             lambda _e: self.hands.tell("resume"))
        elif kind == "overheard":
            if not self.checking:               # one at a time: nobody needs yesterday's small talk checked
                self.checking = True
                wav = encode_wav(value)
                self._background(lambda: self.client.voice_listen(wav), self._on_overheard, lambda _e: self._on_overheard(""))
        elif self.talk_btn.cget("text") != "Done":
            return                              # cancelled in the meantime
        elif kind == "ready":
            threading.Thread(target=chime, daemon=True).start()
        elif kind == "heard":
            self._on_heard(encode_wav(value))
        elif kind == "nothing":
            self._stop_listening("I didn't hear anything.")
        elif kind == "stranger":
            self._stop_listening("That didn't sound like you, so I ignored it.")

    def _on_overheard(self, text: str) -> None:
        """Anything that doesn't start with her name is forgotten right here."""
        self.checking = False
        rest = after_name(text)
        if rest is None or not self.hands.active or self.speaker.active or not self._may_listen():
            return
        if any(c.isalnum() for c in rest):
            self._activity()
            self._on_words(rest)
        else:
            self.hands.tell("wake")

    def _on_maybe_stop(self, text: str) -> None:
        if is_stop(text):
            self._finish_speech()
            self.speaker.stop()
        self.hands.tell("resume")

    # -- learning your voice -----------------------------------------------------
    def teach_voice(self) -> None:
        if self.lesson is not None:
            self.lesson = None
            self.hands.tell("cancel")
            self._sys("Okay, never mind.")
        elif self.hands.knows_me:
            self.hands.forget()
            self._sys("I forgot your voice and listen to everyone now. Press Anyone's voice to teach me again.")
        elif self._may_listen():
            self.speaker.stop()
            self._finish_speech()
            self.lesson = []
            self._sys("Let me learn your voice. Read three sentences out loud, the way you normally talk.")
            self._next_sentence()
        self._show_hands()

    def _next_sentence(self) -> None:
        self._sys(f"{len(self.lesson) + 1}. \u201c{READ_ALOUD[len(self.lesson)]}\u201d")
        self.hands.tell("listen")
        self._show_hands()

    def _on_lesson(self, kind: str, value) -> None:
        if kind == "nothing":
            self.lesson = None
            self._sys("I didn't hear anything, so I stopped. Press Anyone's voice to try again.")
        elif kind == "heard":
            if len(value) < 2.5 * 16000:
                self._sys("That was very short. Please read the whole sentence.")
            else:
                self.lesson.append(value)
            if len(self.lesson) < len(READ_ALOUD):
                self._next_sentence()
                return
            clips, self.lesson = self.lesson, None
            try:
                learned = self.hands.learn(clips)
            except Exception as e:
                self._sys(f"I couldn't learn your voice: {e}")
            else:
                self._sys("Got it. From now on I only listen to you. Very short words can still come from anyone."
                          if learned else "Those three didn't sound like the same person. Try again somewhere quieter.")
        self._show_hands()

    def _escape(self) -> None:
        self.entry.delete(0, "end")
        self.speaker.stop()
        if self.ears.active:
            self.ears.cancel()
            self._stop_listening()
        elif self.hands.active and self.talk_btn.cget("text") == "Done":
            self.hands.tell("cancel")
            self._stop_listening()

    def _toggle_debug(self) -> None:
        if self.debug.winfo_ismapped():
            self.debug.pack_forget()
        else:
            self.debug.pack(pady=(0, 10))

    def _toggle_topmost(self) -> None:
        self.root.attributes("-topmost", not self.root.attributes("-topmost"))
        self._sys("always on top: " + ("on" if self.root.attributes("-topmost") else "off"))

    def write(self, text: str, tag: str | tuple, name: str | None = None) -> None:
        tags = (tag,) if isinstance(tag, str) else tuple(tag)
        self.log.configure(state="normal")
        if self.log.index("end-1c") != "1.0":
            self.log.insert("end", "\n")
        if name:
            self.log.insert("end", f"{name}  ", tags + ("name",))
        self.log.insert("end", text, tags)
        self.log.configure(state="disabled")
        self.log.see("end")

    def _append(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text, "loji")
        self.log.configure(state="disabled")
        self.log.see("end")

    def _sys(self, text: str) -> None:
        self.write(text, "sys")

    # -- emotion / state -----------------------------------------------------
    def set_emotion(self, emotion: str, hold: float | None = None) -> None:
        self.emotion = emotion if emotion in EXPRESSIONS else "neutral"
        self.renderer.set_emotion(self.emotion)
        hold = self.cfg.emotion_hold_seconds if hold is None else hold
        self.emotion_until = time.monotonic() + hold if self.emotion != "neutral" else 0.0
        self._update_mood()

    def set_state(self, state: str) -> None:
        self.state = state
        self.renderer.set_state(state)
        self._update_mood()

    def preview(self, emotion: str) -> None:
        """Test panel: show an emotion without chatting."""
        self.set_state("idle")
        self.set_emotion(emotion, hold=30)

    def _update_mood(self) -> None:
        label = self.emotion.upper()
        if self.state in ("listening", "thinking", "error"):
            label = self.state.upper()
        elif self.state == "speaking":
            label = f"{self.emotion.upper()}  ·  speaking"
        self.mood.configure(text=label)

    def _activity(self) -> None:
        self.last_activity = time.monotonic()
        if self.asleep:
            self.asleep = False
            self.set_emotion("surprised", hold=1.5)

    def _poke(self) -> None:
        if self.state == "idle" and not self.asleep:
            self.set_emotion("surprised" if self.emotion != "surprised" else "happy", hold=2.0)

    def _on_typing(self, event) -> None:
        if event.keysym in ("Return", "Escape"):
            return
        if self.state in ("idle", "listening") and self.entry.get().strip():
            self.listen_until = time.monotonic() + 3.0
            if self.state != "listening":
                self.set_state("listening")

    # -- network (worker threads, results handled on the Tk thread) ----------
    def _background(self, fn, on_ok, on_err=None) -> None:
        def run():
            try:
                self.results.put((on_ok, fn()))
            except CoreError as e:
                self.results.put((on_err or self._on_error, e))
        threading.Thread(target=run, daemon=True).start()

    def _startup(self) -> dict:
        info = self.client.health()
        return {"health": info, "history": self.client.history(12), "pending": self.client.pending(),
                "voice": self._voice_status()}

    def _voice_status(self) -> dict:
        try:
            return self.client.voice_status()
        except CoreError:                       # an older core: chatting still works
            return {"installed": False, "installing": False, "progress": "", "error": ""}

    def _on_startup(self, data: dict) -> None:
        h = data["health"]
        tools = "tools on" if h.get("tools_enabled") else "tools off"
        self.status.configure(text=f"●  {h.get('model', '?')}  ·  {tools}  ·  {self.cfg.core_url}",
                              fg=OK if h.get("ollama") else ERR)
        if not h.get("ollama"):
            self._sys("Core is up but Ollama isn't answering. Start Ollama, then try again.")
        for m in data["history"]:
            if m["role"] == "user":
                self.write(with_names(m["content"], [f["name"] for f in m.get("attachments", [])]),
                           ("you", "old"), "You")
            else:
                self.write(m["content"], ("loji", "old"), "Loji")
        if data["history"]:
            self._sys("(earlier messages)")
        if data["pending"]:
            p = data["pending"][-1]
            self._show_pending({"run_id": p["run_id"], "summary": p["summary"]})
        self._on_voice(data["voice"])
        self.set_emotion("happy", hold=3)

    def _on_error(self, err: Exception) -> None:
        self.busy = False
        self.send_btn.configure(state="normal")
        self.write(str(err), "err")
        if "can't reach" in str(err):   # not when she just can't read a file
            self.status.configure(text=f"●  offline  ·  {self.cfg.core_url}", fg=ERR)
        self.set_state("error")
        self.emotion_until = time.monotonic() + 4  # error face, then back to idle

    def _on_files_error(self, err: Exception, text: str, files: list) -> None:
        """Put the message back so nothing has to be picked again."""
        self._on_error(err)
        if not self.files and not self.entry.get():
            self.files = files
            self.entry.insert(0, text)
            self._show_files()

    def send(self) -> None:
        text = self.entry.get().strip()
        if not (text or self.files) or self.busy:
            return
        if self.pending:
            self._sys("Approve or deny the pending action first.")
            return
        self.entry.delete(0, "end")
        self._send_text(text)

    def _send_text(self, text: str) -> None:
        self._finish_speech()
        self.speaker.stop()
        files, self.files = self.files, []
        self._show_files()
        self.write(with_names(text, [name for name, _ in files]), "you", "You")
        self.busy = True
        self.send_btn.configure(state="disabled")
        self.set_state("thinking")
        if files:
            self._background(lambda: self.client.chat(text, self.cfg.use_tools, files), self._on_reply,
                             lambda e: self._on_files_error(e, text, files))
        else:
            self._background(lambda: self.client.chat(text, self.cfg.use_tools), self._on_reply)

    def _confirm(self, approve: bool) -> None:
        if not self.pending or self.busy:
            return
        run_id = self.pending["run_id"]
        self._hide_pending()
        self._sys("approved" if approve else "denied")
        self.busy = True
        self.set_state("thinking")
        self._background(lambda: self.client.confirm(run_id, approve), self._on_reply)

    def _on_reply(self, data: dict) -> None:
        self.busy = False
        self.send_btn.configure(state="normal")
        if self.state == "error":
            self.status.configure(fg=OK)
        self.speak(data.get("reply", ""), data.get("emotion", "neutral"))
        if data.get("pending_action"):
            self._show_pending(data["pending_action"])

    def _show_pending(self, action: dict) -> None:
        self.pending = action
        self.pending_label.configure(text=f"Loji wants to do this:\n{action['summary']}")
        self.pending_bar.pack(fill="x", padx=12, pady=(8, 0), before=self.entry.master)

    def _hide_pending(self) -> None:
        self.pending = None
        self.pending_bar.pack_forget()

    # -- speaking ------------------------------------------------------------
    def speak(self, text: str, emotion: str) -> None:
        self.set_emotion(emotion)
        self.write("", "loji", "Loji")
        self.speech = list(text)
        self.speech_budget = 0.0
        self.set_state("speaking")
        if self.voice_on and self.voice_ready:
            self.speaker.say(text)

    def _finish_speech(self) -> None:
        if self.speech:
            self._append("".join(self.speech))
            self.speech = []

    def _speak_step(self, dt: float) -> None:
        rate = max(self.cfg.chars_per_second, len(self.speech) / 8.0)  # long replies speed up
        self.speech_budget += rate * dt
        n = int(self.speech_budget)
        target = self.talk * 0.5
        if n and self.speech:
            self.speech_budget -= n
            chunk, self.speech = self.speech[:n], self.speech[n:]
            self._append("".join(chunk))
            last = chunk[-1]
            target = 1.0 if last in VOWELS else 0.15 if last in " \n.,!?;:" else 0.5
        voiced = self.speaker.active
        if voiced:                              # the mouth follows the sound, not the typing
            target = self.speaker.level
        self.talk += (target - self.talk) * 0.6
        self.renderer.set_talk_level(self.talk)
        if voiced:
            self.last_activity = time.monotonic()
        if not self.speech and not voiced:
            self.talk = 0.0
            self.renderer.set_talk_level(0.0)
            self.emotion_until = time.monotonic() + self.cfg.emotion_hold_seconds
            self.set_state("idle")

    # -- main loop -----------------------------------------------------------
    def step(self, now: float, dt: float) -> None:
        while True:
            try:
                cb, value = self.results.get_nowait()
            except queue.Empty:
                break
            cb(value)
        if now >= self.next_style_check:
            self.next_style_check = now + 1.0
            self.follow_style()
            self.follow_voice()
        if self.next_install_check and now >= self.next_install_check:
            self.next_install_check = now + 60  # until the answer is here
            self._background(self.client.voice_status, self._on_voice, self._on_voice_error)
        if self.state == "speaking":
            self._speak_step(dt)
        elif self.state == "listening" and not self.busy and (now > self.listen_until or not self.entry.get().strip()):
            self.set_state("idle")
        elif self.state == "error" and now > self.emotion_until:
            self.set_state("idle")
            self.set_emotion("concerned", hold=4)
        elif self.state == "idle":
            if self.emotion_until and now > self.emotion_until:
                self.set_emotion("neutral")
            idle_for = now - self.last_activity
            if (not self.asleep and not self.busy and self.cfg.sleep_after_minutes > 0
                    and idle_for > self.cfg.sleep_after_minutes * 60):
                self.asleep = True
                self.set_emotion("sleepy", hold=10 ** 9)
        self.renderer.tick(dt)

    def _loop(self) -> None:
        now = time.monotonic()
        dt, self.last_tick = min(now - self.last_tick, 0.1), now  # a stall must not skip her speech
        try:
            self.step(now, dt)
        finally:
            spent = int((time.monotonic() - now) * 1000)
            self.root.after(max(5, 33 - spent), self._loop)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m clients.avatar", description="Loji avatar window")
    ap.add_argument("--config", help="config.yaml path (default: repo config.yaml)")
    ap.add_argument("--url", help="core URL, e.g. http://127.0.0.1:8765")
    ap.add_argument("--session", help="session id (default from config)")
    ap.add_argument("--renderer", choices=sorted(RENDERERS))
    ap.add_argument("--sprites", help="sprite folder for --renderer sprites")
    ap.add_argument("--topmost", action="store_true", help="keep the window above others")
    a = ap.parse_args(argv)
    s = load_settings(a.config)
    over = {"core_url": a.url, "session_id": a.session, "renderer": a.renderer, "sprite_dir": a.sprites,
            "topmost": a.topmost or None}
    s = replace(s, **{k: v for k, v in over.items() if v is not None})
    if not a.renderer and not a.sprites and s.renderer in STYLES:
        s = replace(s, renderer=saved_style() or s.renderer)
    if a.sprites and not a.renderer:
        s = replace(s, renderer="sprites")
    root = tk.Tk()
    set_icon(root, "Loji.Chat")
    app = AvatarApp(root, s)
    root.mainloop()
    app.hands.stop()
