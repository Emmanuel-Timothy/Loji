"""Control window: one place to start, stop and watch all of Loji.

All checks and actions run on worker threads; results come back through a
queue, so the window never freezes while something starts.
"""
from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox

from clients.avatar.app import ICON, STYLE_FILE, load_settings, save_style, saved_style, set_icon
from clients.avatar.client import CoreError, LojiClient
from clients.avatar.renderers import STYLES, make_renderer

from loji.apps import APPS_FILE, EXAMPLE_FILE, AppError

from .parts import (FAILED, NO_WINDOW, OFF, ORDER, ROOT, RUNNING, SETUP, STARTING, STOPPING, TITLES, PartError,
                    Parts, Status, tail)

WINDOW_TITLE = "Loji control"
BG, PANEL, LINE, FG, DIM = "#1e1e1e", "#262626", "#383838", "#e6e6e6", "#a0a0a0"
OK, WARN, ERR = "#5fd38d", "#ffd27a", "#ff7b72"
BUTTON, BUTTON_HOVER = "#3a3a3a", "#4a4a4a"
COLORS = {RUNNING: OK, STARTING: WARN, STOPPING: WARN, FAILED: ERR, OFF: "#6a6a6a", SETUP: "#6a6a6a"}


def open_app_list(path: Path = APPS_FILE) -> None:
    if not path.exists():
        path.write_text(EXAMPLE_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.Popen(["notepad.exe", str(path)])


def summary(st: dict[str, Status]) -> tuple[str, str]:
    """(headline, face emotion) for the whole of Loji."""
    states = {k: s.state for k, s in st.items()}
    if any(v == STOPPING for v in states.values()):
        return "Stopping", "sleepy"
    starting = [k for k, v in states.items() if v == STARTING]
    if starting:
        return f"Starting {TITLES[starting[0]]}", "thinking"
    failed = [k for k, v in states.items() if v == FAILED]
    if failed:
        return f"{TITLES[failed[0]]} has a problem", "concerned"
    if states["core"] == RUNNING and states["ollama"] == RUNNING:
        return "Loji is on", "happy"
    if states["core"] == RUNNING:
        return "Loji is on, but the model is off", "concerned"
    return "Loji is off", "sleepy"


class ControlApp:
    def __init__(self, root: tk.Tk, parts: Parts, poll: bool = True, style_file: Path = STYLE_FILE):
        self.root, self.parts, self.style_file = root, parts, style_file
        self.face = None
        self.faces: dict = {}
        self.mood = ("sleepy", "idle")   # emotion, state
        self.seen_style = saved_style(style_file)
        self.next_style_check = 0.0
        self.results: queue.Queue = queue.Queue()
        self.status: dict[str, Status] = {}
        self.busy = 0
        self.stopping_all = False
        self.closed = threading.Event()
        self.look_now = threading.Event()
        self.px = lambda n: round(n * root.winfo_fpixels("1i") / 96)
        self.last_tick = time.monotonic()
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(50, self._loop)
        if poll:
            threading.Thread(target=self._watch, daemon=True).start()

    # -- UI --------------------------------------------------------------------
    def _button(self, master, text: str, command, width: int = 8, bg: str = BUTTON, fg: str = FG) -> tk.Button:
        b = tk.Button(master, text=text, command=command, width=width, bg=bg, fg=fg, relief="flat", bd=0,
                      activebackground=BUTTON_HOVER, activeforeground=FG, disabledforeground="#777777",
                      font=self.font, pady=self.px(4), cursor="hand2", highlightthickness=1,
                      highlightbackground=bg, highlightcolor=FG)
        return b

    def _build(self) -> None:
        r, px = self.root, self.px
        r.title(WINDOW_TITLE)
        r.configure(bg=BG)
        r.resizable(False, False)
        base = tkfont.nametofont("TkDefaultFont").actual("family")
        self.font, small = (base, 10), (base, 9)

        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=px(20), pady=(px(16), px(12)))
        self.stage = tk.Frame(head, bg=BG)
        self.stage.pack(side="left")
        text = tk.Frame(head, bg=BG)
        text.pack(side="left", fill="x", expand=True, padx=(px(14), 0))
        self.headline = tk.Label(text, text="Checking what's running", bg=BG, fg=FG, font=(base, 14, "bold"),
                                 anchor="w", justify="left", wraplength=px(175))
        self.headline.pack(fill="x")
        self.main_btn = self._button(text, "Start Loji", self.toggle_all, width=14, bg="#2f6f4a", fg="#ffffff")
        self.main_btn.pack(anchor="w", pady=(px(8), 0))
        self.style_btn = self._button(text, "", self.switch_style, width=14, bg="#1a0a0d", fg="#ff6a5e")
        self.style_btn.pack(anchor="w", pady=(px(6), 0))
        avatar = load_settings()
        self.sprite_dir = ROOT / avatar.sprite_dir
        wanted = avatar.renderer
        if wanted in STYLES:
            wanted = self.seen_style or wanted
        try:
            self.show_style(wanted)
        except (RuntimeError, OSError):  # Pillow or the sprite folder missing: the plain face still works
            self.show_style("face")

        box = tk.Frame(r, bg=PANEL)
        box.pack(fill="x", padx=px(20))
        self.rows: dict[str, dict] = {}
        for i, key in enumerate(ORDER):
            if i:
                tk.Frame(box, bg=LINE, height=1).pack(fill="x", padx=px(12))
            row = tk.Frame(box, bg=PANEL)
            row.pack(fill="x", padx=px(12), pady=px(9))
            dot = tk.Label(row, text="●", bg=PANEL, fg=COLORS[OFF], font=(base, 12))
            dot.pack(side="left", anchor="n")
            btn = self._button(row, "Start", lambda k=key: self.toggle(k), width=6)
            btn.pack(side="right", padx=(px(6), 0))
            log = self._button(row, "Log", lambda k=key: self.show_log(k), width=4, bg=PANEL, fg=DIM)
            log.pack(side="right", padx=(px(6), 0))
            mid = tk.Frame(row, bg=PANEL)
            mid.pack(side="left", fill="x", expand=True, padx=(px(8), 0))
            tk.Label(mid, text=TITLES[key], bg=PANEL, fg=FG, font=self.font, anchor="w").pack(fill="x")
            detail = tk.Label(mid, text="Checking", bg=PANEL, fg=DIM, font=small, anchor="w", justify="left",
                              wraplength=px(275))
            detail.pack(fill="x")
            btn.configure(state="disabled")
            self.rows[key] = {"dot": dot, "btn": btn, "log": log, "detail": detail}

        net = tk.Frame(r, bg=BG)
        net.pack(fill="x", padx=px(20), pady=(px(12), 0))
        self.tools_var = tk.BooleanVar(value=self.parts.tools_on())
        tk.Checkbutton(net, text="Let Loji use the internet, this PC and your apps", variable=self.tools_var,
                       command=self.set_tools, bg=BG, fg=FG, selectcolor=PANEL, activebackground=BG,
                       activeforeground=FG, font=self.font, anchor="w", bd=0, highlightthickness=1,
                       highlightbackground=BG, highlightcolor=FG, cursor="hand2").pack(fill="x")
        tk.Label(net, text="Applies from the next message, in the chat window and on Telegram. On Discord only web search.", bg=BG, fg=DIM,
                 font=small, anchor="w").pack(fill="x", padx=(px(22), 0))
        self.voice_var = tk.BooleanVar(value=self.parts.voice_on())
        tk.Checkbutton(net, text="Read replies out loud in the chat window", variable=self.voice_var,
                       command=self.set_voice, bg=BG, fg=FG, selectcolor=PANEL, activebackground=BG,
                       activeforeground=FG, font=self.font, anchor="w", bd=0, highlightthickness=1,
                       highlightbackground=BG, highlightcolor=FG, cursor="hand2").pack(fill="x", pady=(px(6), 0))

        more = tk.Frame(net, bg=BG)
        more.pack(anchor="w", padx=(px(22), 0), pady=(px(8), 0))
        self._button(more, "Choose her apps", self.edit_apps, width=16).pack(side="left")
        self._button(more, "What she remembers", self.show_memory, width=20).pack(side="left", padx=(px(8), 0))
        self._button(more, "Her library", self.show_library, width=11).pack(side="left", padx=(px(8), 0))

        foot = tk.Frame(r, bg=BG)
        foot.pack(fill="x", padx=px(20), pady=(px(12), px(16)))
        self.notice = tk.Label(foot, text="", bg=BG, fg=DIM, font=small, anchor="w", justify="left",
                               wraplength=px(270))
        self.notice.pack(side="left", fill="x", expand=True)
        self._button(foot, "Add desktop shortcut", self.add_shortcut, width=20).pack(side="right")

    # -- her picture (the style is shared with the chat window) ------------------
    def show_style(self, name: str) -> None:
        new = self.faces.get(name)
        if new is None:
            opts = {"sprite_dir": str(self.sprite_dir)} if name == "sprites" else {}
            new = self.faces[name] = make_renderer(name, self.stage, self.px(204), self.px(144), bg=BG, **opts)
        if self.face is not None:
            self.face.widget.pack_forget()
        self.face, self.style = new, name
        self.set_mood(*self.mood)
        new.tick(0.1)
        new.widget.pack()
        self.style_btn.configure(text="Colour style" if name == "redline" else "Red line style")

    def set_mood(self, emotion: str, state: str) -> None:
        self.mood = (emotion, state)
        self.face.set_state(state)
        self.face.set_emotion(emotion)

    def switch_style(self) -> None:
        name = STYLES[1] if self.style == STYLES[0] else STYLES[0]
        try:
            self.show_style(name)
        except RuntimeError as e:
            self.say(str(e), error=True)
            return
        save_style(name, self.style_file)
        self.seen_style = name

    def follow_style(self) -> None:
        """Pick up a switch made in the chat window."""
        name = saved_style(self.style_file)
        if name and name != self.seen_style:
            self.seen_style = name
            if name != self.style:
                try:
                    self.show_style(name)
                except RuntimeError as e:
                    self.say(str(e), error=True)

    def say(self, text: str, error: bool = False) -> None:
        self.notice.configure(text=text, fg=ERR if error else DIM)

    def show(self, st: dict[str, Status]) -> None:
        self.status = st
        for key, s in st.items():
            row = self.rows[key]
            row["dot"].configure(fg=COLORS[s.state])
            row["detail"].configure(text=s.detail, fg=ERR if s.state == FAILED else DIM)
            on = s.state in (RUNNING, STARTING)
            row["btn"].configure(text="Stop" if on or s.state == STOPPING else "Start",
                                 state="disabled" if s.state in (STOPPING, SETUP) or self.stopping_all else "normal")
            row["log"].configure(state="normal" if self.parts.log_path(key).exists() else "disabled")
        head, emotion = summary(st)
        self.headline.configure(text=head)
        self.set_mood(emotion, "thinking" if emotion == "thinking" else "idle")
        self.main_btn.configure(text="Stop Loji" if self.loji_on() else "Start Loji",
                                bg=BUTTON if self.loji_on() else "#2f6f4a",
                                state="disabled" if self.stopping_all else "normal")

    def loji_on(self) -> bool:
        core = self.status.get("core")
        return self.busy > 0 or bool(core and core.state in (RUNNING, STARTING))

    # -- actions ---------------------------------------------------------------
    def _do(self, fn, *args, done=None, all_parts: bool = False) -> None:
        self.say("")
        self.busy += all_parts

        def run():
            error = ""
            try:
                fn(*args)
            except PartError as e:
                error = str(e)
            except Exception as e:  # keep the window alive, but say what broke
                traceback.print_exc()
                error = f"{type(e).__name__}: {e}"

            def finish():
                self.busy -= all_parts
                if error:
                    self.say(error, error=True)
                if done:
                    done(error)
                self.look_now.set()
            self.results.put(finish)
        threading.Thread(target=run, daemon=True).start()
        self.look_now.set()

    def toggle(self, key: str) -> None:
        s = self.status.get(key)
        if s and s.state in (RUNNING, STARTING):
            self._do(self.parts.stop, key)
        else:
            self._do(self.parts.start, key)

    def toggle_all(self) -> None:
        if not self.loji_on():
            self._do(self.parts.start_all, all_parts=True)
            self.main_btn.configure(text="Stop Loji", bg=BUTTON)
        else:
            self.stop_all()

    def stop_all(self, done=None) -> None:
        self.stopping_all = True
        self.main_btn.configure(state="disabled")

        def finished(error: str) -> None:
            self.stopping_all = False
            if done:
                done(error)
        self._do(self.parts.stop_all, done=finished)

    def set_tools(self) -> None:
        on = self.tools_var.get()
        try:
            self.parts.set_tools(on)
        except OSError as e:
            self.tools_var.set(self.parts.tools_on())
            self.say(f"Could not save the switch: {e}", error=True)
            return
        hermes = self.status.get("hermes")
        if on and hermes and hermes.state in (OFF, FAILED):
            self.say("Start the Hermes part too, that's what does the searching.")
        else:
            self.say("")
        self.look_now.set()

    def set_voice(self) -> None:
        on = self.voice_var.get()
        try:
            self.parts.set_voice(on)
        except OSError as e:
            self.voice_var.set(self.parts.voice_on())
            self.say(f"Could not save the switch: {e}", error=True)
            return
        self.say("Her voice isn't installed yet. Press Get voice in the chat window."
                 if on and not self.parts.voice_installed() else "")

    def show_log(self, key: str) -> None:
        win = tk.Toplevel(self.root, bg=BG)
        win.title(f"{TITLES[key]} log")
        win.geometry(f"{self.px(760)}x{self.px(420)}")
        sb = tk.Scrollbar(win)
        sb.pack(side="right", fill="y")
        box = tk.Text(win, bg=PANEL, fg=FG, font=("Consolas", 9), relief="flat", wrap="word", padx=self.px(10),
                      pady=self.px(8), yscrollcommand=sb.set)
        box.pack(fill="both", expand=True)
        sb.configure(command=box.yview)
        box.insert("1.0", tail(self.parts.log_path(key)) or "Nothing logged yet.")
        box.configure(state="disabled")
        box.see("end")
        win.bind("<Escape>", lambda _e: win.destroy())
        box.focus_set()

    def edit_apps(self) -> None:
        """Open her app list (apps.yaml) in Notepad. Changes count from the next message."""
        try:
            open_app_list()
        except (AppError, OSError) as e:
            self.say(f"Could not open the app list: {e}", error=True)
        else:
            self.say("Save the list when you're done. It counts from the next message.")

    def show_memory(self) -> None:
        core = self.status.get("core")
        if not core or core.state != RUNNING:
            self.say("Start Loji first, then you can see what she remembers.")
            return
        MemoryWindow(self, LojiClient(self.parts.urls["core"]))

    def show_library(self) -> None:
        core = self.status.get("core")
        if not core or core.state != RUNNING:
            self.say("Start Loji first, then you can see her library.")
            return
        LibraryWindow(self, LojiClient(self.parts.urls["core"]))

    def add_shortcut(self) -> None:
        def done(error: str) -> None:
            if not error:
                self.say("Added Loji to your desktop.")
        self._do(make_shortcut, done=done)

    def close(self) -> None:
        if self.stopping_all:
            return
        if self.loji_on():
            answer = messagebox.askyesnocancel(
                "Close Loji control", "Stop Loji too?\n\nYes: stop everything.\n"
                                      "No: close this window and leave Loji running.", parent=self.root)
            if answer is None:
                return
            if answer:
                self.stop_all(done=lambda error: None if error else self.quit())
                return
            self.parts.cancel_start.set()
        self.quit()

    def quit(self) -> None:
        self.closed.set()
        self.look_now.set()
        self.root.destroy()

    # -- loops -----------------------------------------------------------------
    def _watch(self) -> None:
        while not self.closed.is_set():
            self.look_now.clear()
            try:
                st = self.parts.snapshot()
                self.results.put(lambda st=st: self.show(st))
            except Exception as e:
                traceback.print_exc()
                self.results.put(lambda e=e: self.say(f"Could not check Loji: {e}", error=True))
            self.look_now.wait(2)
            time.sleep(0.1)

    def pump(self) -> None:
        while not self.closed.is_set():
            try:
                self.results.get_nowait()()
            except queue.Empty:
                return

    def _loop(self) -> None:
        now = time.monotonic()
        dt, self.last_tick = now - self.last_tick, now
        try:
            self.pump()
            if not self.closed.is_set() and self.root.state() != "iconic":  # don't draw while minimised
                if now >= self.next_style_check:
                    self.next_style_check = now + 1.0
                    self.follow_style()
                    self.voice_var.set(self.parts.voice_on())
                self.face.tick(dt)
        finally:
            if not self.closed.is_set():
                self.root.after(80, self._loop)


class MemoryWindow:
    """Everything Loji has saved about the user, with a Forget button for each."""
    TITLE = "What Loji remembers"

    def __init__(self, app: ControlApp, client: LojiClient):
        self.app, self.client = app, client
        px = app.px
        self.win = tk.Toplevel(app.root, bg=BG)
        self.win.title(self.TITLE)
        self.win.geometry(f"{px(560)}x{px(460)}")
        self.win.minsize(px(380), px(240))
        self.head = tk.Label(self.win, text="Loading", bg=BG, fg=DIM, font=app.font, anchor="w", justify="left",
                             wraplength=px(520))
        self.head.pack(fill="x", padx=px(20), pady=(px(16), px(10)))
        frame = tk.Frame(self.win, bg=PANEL)
        frame.pack(fill="both", expand=True, padx=px(20), pady=(0, px(16)))
        bar = tk.Scrollbar(frame)
        bar.pack(side="right", fill="y")
        self.canvas = tk.Canvas(frame, bg=PANEL, highlightthickness=0, yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.configure(command=self.canvas.yview)
        self.box = tk.Frame(self.canvas, bg=PANEL)
        self.item = self.canvas.create_window(0, 0, anchor="nw", window=self.box)
        self.labels: list[tk.Label] = []
        self.buttons: dict[int, tk.Button] = {}
        self.box.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._fit)
        self.win.bind("<MouseWheel>", self._wheel)
        self.win.bind("<Escape>", lambda _e: self.win.destroy())
        self.win.focus_set()
        self.load()

    def _wheel(self, event) -> None:
        if self.box.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _fit(self, event) -> None:
        self.canvas.itemconfigure(self.item, width=event.width)
        for label in self.labels:
            label.configure(wraplength=max(self.app.px(120), event.width - self.app.px(120)))

    def _do(self, fn, then) -> None:
        def run():
            try:
                out, error = fn(), ""
            except CoreError as e:
                out, error = None, str(e)

            def finish():
                if self.win.winfo_exists():
                    if error:
                        self.head.configure(text=error, fg=ERR)
                    then(out, error)
            self.app.results.put(finish)
        threading.Thread(target=run, daemon=True).start()

    def load(self) -> None:
        self._do(self.client.facts, lambda facts, error: None if error else self.show(facts))

    def show(self, facts: list[dict]) -> None:
        px = self.app.px
        for child in self.box.winfo_children():
            child.destroy()
        self.labels, self.buttons = [], {}
        self.head.configure(fg=DIM, text="She picks these up from your chats, and uses them in later ones. Forget deletes one for good."
                            if facts else "Nothing yet. She picks things up by herself while you chat.")
        width = max(px(120), self.canvas.winfo_width() - px(120))
        for f in reversed(facts):       # newest first
            row = tk.Frame(self.box, bg=PANEL)
            row.pack(fill="x", padx=px(12), pady=px(6))
            b = self.app._button(row, "Forget", lambda i=f["id"]: self.forget(i), width=7)
            b.pack(side="right", padx=(px(8), 0), anchor="n")
            label = tk.Label(row, text=f["fact"], bg=PANEL, fg=FG, font=self.app.font, anchor="w", justify="left", wraplength=width)
            label.pack(side="left", fill="x", expand=True)
            self.labels.append(label)
            self.buttons[f["id"]] = b

    def forget(self, fact_id: int) -> None:
        self.buttons[fact_id].configure(state="disabled")

        def then(_out, error: str) -> None:
            if error and "404" not in error:
                self.buttons[fact_id].configure(state="normal")
            else:
                self.load()
        self._do(lambda: self.client.forget_fact(fact_id), then)


class LibraryWindow(MemoryWindow):
    """The documents she can search, and what she is reading now."""
    TITLE = "Loji's library"

    def __init__(self, app: ControlApp, client: LojiClient):
        self.shown = None
        super().__init__(app, client)
        self.folder = ""
        self.open_btn = app._button(self.win, "Open the folder", self.open_folder, width=16)
        self.open_btn.configure(state="disabled")
        self.open_btn.pack(anchor="w", padx=app.px(20), pady=(0, app.px(16)))
        self._do(client.library_scan, lambda _out, _error: None)    # new files show up right away

    def load(self) -> None:
        def then(data, error: str) -> None:
            if not error:
                self.show(data)
            self.win.after(2000, self.load)
        self._do(self.client.library, then)

    def open_folder(self) -> None:
        try:
            os.startfile(self.folder)
        except (AttributeError, OSError) as e:
            self.head.configure(text=f"Could not open {self.folder}: {e}", fg=ERR)

    def show(self, data: dict) -> None:
        if data == self.shown:      # nothing new: keep the scroll position
            return
        px, docs = self.app.px, data["documents"]
        self.shown, self.folder = data, data["folder"]
        self.open_btn.configure(state="normal" if data["set_up"] else "disabled")
        for child in self.box.winfo_children():
            child.destroy()
        self.labels = []
        if not data["set_up"]:
            text = "Not set up yet. docs/library.md has the one command it needs."
        elif data["reading"]:
            text = f"Reading {data['reading']}. {data['waiting']} left."
        elif data["problem"]:
            text = data["problem"]
        elif docs:
            text = "She looks in these when you ask her something. Put more in the folder and she reads them within a minute."
        else:
            text = "Empty. Put PDF, Word, PowerPoint, Excel or text files in the folder and she reads them within a minute."
        self.head.configure(text=text, fg=ERR if data["problem"] and not data["reading"] else DIM)
        width = max(px(120), self.canvas.winfo_width() - px(120))
        for d in docs:
            row = tk.Frame(self.box, bg=PANEL)
            row.pack(fill="x", padx=px(12), pady=px(5))
            for text, color in ((d["path"], FG), (d["error"] or d["note"], ERR if d["error"] else DIM)):
                if text:
                    label = tk.Label(row, text=text, bg=PANEL, fg=color, font=self.app.font, anchor="w", justify="left", wraplength=width)
                    label.pack(fill="x")
                    self.labels.append(label)


def make_shortcut(folder: Path | None = None) -> None:
    """Loji.lnk on the desktop: opens this window with no console."""
    script = ("$d = if ($env:LOJI_DIR) { $env:LOJI_DIR } else { [Environment]::GetFolderPath('Desktop') }; "
              "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Loji.lnk')); "
              "$s.TargetPath = $env:LOJI_EXE; $s.Arguments = '-m clients.control'; "
              "$s.WorkingDirectory = $env:LOJI_ROOT; $s.IconLocation = $env:LOJI_ICON; "
              "$s.Description = 'Start, stop and watch Loji'; $s.Save()")
    env = {**os.environ, "LOJI_EXE": str(Path(sys.executable).with_name("pythonw.exe")), "LOJI_ROOT": str(ROOT),
           "LOJI_ICON": str(ICON), "LOJI_DIR": str(folder or "")}
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                           creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PartError(f"Could not add the shortcut: {e}") from e
    if r.returncode or r.stderr.strip():
        raise PartError(f"Could not add the shortcut: {r.stderr.strip()[:200]}")


def focus_open_window() -> bool:
    """If a control window is already open, bring it to the front."""
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = ctypes.c_void_p
    hwnd = user32.FindWindowW(None, WINDOW_TITLE)
    if not hwnd:
        return False
    user32.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
    user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    return True


def main() -> None:
    if focus_open_window():
        return
    if os.name == "nt":
        try:  # sharp text on scaled displays
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    set_icon(root, "Loji.Control")
    try:
        ControlApp(root, Parts())
    except Exception as e:  # pythonw has no console to print to
        root.withdraw()
        messagebox.showerror(WINDOW_TITLE, f"The control window could not open.\n\n{type(e).__name__}: {e}")
        raise
    root.mainloop()
