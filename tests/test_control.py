"""Control window tests: fake parts only, nothing of the real Loji is touched."""
import json
import queue
import socket
import subprocess
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from clients.control import parts as P
from clients.control.app import summary
from loji.config import load_config
from loji.server import create_app
from loji.switches import read_tools_switch, write_tools_switch


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def parts(tmp_path, monkeypatch):
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_enabled=True,
                  ollama_host=f"http://localhost:{free_port()}", hermes_url=f"http://127.0.0.1:{free_port()}",
                  host="127.0.0.1", port=free_port(), library_port=free_port())
    monkeypatch.setitem(P.MODULES, "avatar", "loji_test_fake_avatar")
    monkeypatch.setitem(P.MODULES, "telegram", "loji_test_fake_telegram")
    monkeypatch.setitem(P.MODULES, "discord", "loji_test_fake_discord")
    env = {k: v for k, v in P.BASE_ENV.items() if not k.startswith(("TELEGRAM", "DISCORD", "HERMES"))}
    p = P.Parts(cfg, root=tmp_path, env=env)
    yield p
    for proc in list(p.procs.values()):
        proc.kill()


def serve(url, payload):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = HTTPServer(P.host_port(url), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def until(fn, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


# -- her library ----------------------------------------------------------------
def test_library_part(parts, monkeypatch):
    assert parts.snapshot()["library"] == P.Status(P.SETUP, "Not set up yet, see docs/library.md")
    parts.cfg = replace(parts.cfg, database_url="postgresql://his-own")
    assert "your own" in parts.snapshot()["library"].detail
    parts.cfg = replace(parts.cfg, database_url="")
    monkeypatch.setattr(parts.library, "installed", lambda: True)
    assert parts.snapshot()["library"].state == P.OFF
    stopped = []
    monkeypatch.setattr(parts.library, "running", lambda: not stopped)
    monkeypatch.setattr(parts, "port_open", lambda key: key == "library" and not stopped)
    assert parts.snapshot()["library"].state == P.RUNNING
    monkeypatch.setattr(parts.library, "stop", lambda: stopped.append(1))
    parts.stop("library")
    assert parts.snapshot()["library"].state == P.OFF


def test_library_window(root):
    import tkinter
    from clients.control.app import LibraryWindow
    app = SimpleNamespace(root=root, px=lambda n: n, font=("TkDefaultFont", 10), results=queue.Queue(),
                          _button=lambda m, t, c, **k: tkinter.Button(m, text=t, command=c))
    data = {"set_up": True, "folder": "/x", "problem": "", "reading": "", "waiting": 0, "documents": []}
    client = SimpleNamespace(library=lambda: data, library_scan=lambda: None)
    w = LibraryWindow(app, client)
    w.show(data)
    assert w.head["text"].startswith("Empty")
    w.show({**data, "reading": "a.pdf", "waiting": 3, "documents": [{"path": "b.pdf", "note": "", "error": "broken", "passages": 0}]})
    assert w.head["text"] == "Reading a.pdf. 3 left." and [x["text"] for x in w.labels] == ["b.pdf", "broken"]
    w.show({**data, "set_up": False})
    assert "docs/library.md" in w.head["text"] and str(w.open_btn["state"]) == "disabled"
    w.win.destroy()


# -- the internet switch ------------------------------------------------------
def test_switch_file(tmp_path):
    db = tmp_path / "data" / "loji.db"
    assert read_tools_switch(db) is None
    write_tools_switch(db, False)
    assert read_tools_switch(db) is False
    write_tools_switch(db, True)
    assert read_tools_switch(db) is True
    (db.parent / "switches.json").write_text("{broken")
    assert read_tools_switch(db) is False


def test_switch_off_beats_the_client_without_restart(tmp_path):
    class Hermes:
        calls = 0

        def start(self, *a):
            Hermes.calls += 1
            return type("R", (), {"status": "completed", "output": "[emotion: happy]\nweb", "run_id": "1"})()

        def ping(self):
            return True

        def close(self):
            pass

    class Llm:
        def chat(self, messages):
            return type("R", (), {"content": "[emotion: happy]\nplain", "reasoning": None})()

        def ping(self):
            return True

        def close(self):
            pass
    cfg = replace(load_config(), db_path=tmp_path / "loji.db", agent_enabled=True)
    with TestClient(create_app(cfg, llm=Llm(), hermes=Hermes())) as c:
        def ask(**kw):
            return c.post("/chat", json={"message": "hi", **kw}).json()["used_tools"]
        assert ask() is True
        write_tools_switch(cfg.db_path, False)
        assert ask() is False and ask(use_tools=True) is False
        assert c.get("/health").json()["tools_enabled"] is False
        assert Hermes.calls == 1
        write_tools_switch(cfg.db_path, True)
        assert ask() is True and ask(use_tools=False) is False


# -- checking parts -----------------------------------------------------------
def test_recognises_command_lines():
    assert P.runs_module(["python.exe", "-m", "clients.telegram"], "clients.telegram")
    assert not P.runs_module(["python.exe", "-m", "clients.telegram", "--whoami"], "clients.telegram")
    assert not P.runs_module(["python.exe", "-m", "loji.sysinfo"], "loji")


def test_everything_off_and_setup_hints(parts, tmp_path):
    st = parts.snapshot()
    assert st["core"].state == P.OFF and st["avatar"].state == P.OFF
    assert st["telegram"].state == P.SETUP and "TELEGRAM_BOT_TOKEN" in st["telegram"].detail
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=x\nTELEGRAM_ALLOWED_USER_ID=1\n")
    assert parts.snapshot()["telegram"].state == P.OFF  # noticed without a restart
    assert st["discord"].state == P.SETUP and "DISCORD_OWNER_IDS" in st["discord"].detail
    (tmp_path / ".env").write_text("DISCORD_BOT_TOKEN=x\nDISCORD_OWNER_IDS=1,2\n")
    assert parts.snapshot()["discord"].state == P.OFF


def test_part_started_elsewhere_is_seen_and_not_started_twice(parts):
    srv = serve(parts.urls["core"], {"emotions": [], "model": "m", "tools_enabled": True})
    try:
        assert parts.snapshot()["core"].state == P.RUNNING
        parts.start("core")
        assert "core" not in parts.procs
        parts.set_tools(False)  # a core that doesn't know the switch keeps saying True
        assert "Stop and start" in parts.snapshot()["core"].detail
    finally:
        srv.shutdown()
        srv.server_close()


def test_stranger_on_the_port_is_reported_and_never_killed(parts):
    srv = serve(parts.urls["core"], {"hello": 1})
    try:
        assert parts.snapshot()["core"].state == P.FAILED
        with pytest.raises(P.PartError):
            parts.stop("core")
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_stop_and_crash(parts, monkeypatch, tmp_path):
    (tmp_path / "loji_test_fake_avatar.py").write_text("import time; time.sleep(60)")
    parts.start("avatar")
    proc = parts.procs["avatar"]
    assert until(lambda: parts.snapshot()["avatar"].state == P.RUNNING)
    parts.start("avatar")
    assert parts.procs["avatar"] is proc
    parts.stop("avatar")
    assert proc.wait(5) is not None and parts.snapshot()["avatar"].state == P.OFF

    (tmp_path / "loji_test_fake_avatar.py").write_text("raise SystemExit('no display here')")
    parts.start("avatar")
    assert until(lambda: parts.snapshot()["avatar"].state == P.FAILED)
    assert parts.snapshot()["avatar"].detail == "no display here"


def test_stop_while_looking_is_not_reported_as_a_crash(parts, monkeypatch, tmp_path):
    (tmp_path / "loji_test_fake_avatar.py").write_text("import time; time.sleep(60)")
    parts.start("avatar")

    def stopped_meanwhile(key):
        # Never monkeypatch.undo() here: that brings back the real module names,
        # and stop() would then close Timothy's own chat window.
        parts.processes = real
        parts.stop("avatar")
        return []
    real = parts.processes
    parts.processes = stopped_meanwhile
    assert parts._look("avatar").state == P.OFF
    assert "avatar" not in parts.errors


def test_real_module_names_are_out_of_reach(parts):
    assert P.MODULES["avatar"].startswith("loji_test_") and P.MODULES["telegram"].startswith("loji_test_")


def test_style_is_shared_between_the_windows(parts, tmp_path, root):
    pytest.importorskip("PIL")
    import tkinter as tk

    from clients.avatar.app import AvatarApp, Settings, saved_style
    from clients.control.app import ControlApp

    class Core:
        def health(self):
            return {"model": "m", "ollama": True}

        def history(self, limit=20):
            return []

        def pending(self):
            return []

        def voice_status(self):
            return {"installed": False, "installing": False, "progress": "", "error": ""}
    f = tmp_path / "avatar.json"
    control = ControlApp(root, parts, poll=False, style_file=f)
    chat = AvatarApp(tk.Toplevel(root), Settings(), Core(), style_file=f)
    assert control.style == chat.style == "anime"
    control.switch_style()
    chat.follow_style()
    assert control.style == chat.style == saved_style(f) == "redline"
    chat.switch_style()
    control.follow_style()
    assert control.style == chat.style == "anime" and control.face.emotion == "sleepy"
    control.closed.set()


def test_children_never_get_env_secrets(parts, monkeypatch):
    seen = {}
    monkeypatch.setattr(parts, "missing_setup", lambda k: "")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "secret")  # as load_dotenv would do

    def fake(cmd, **kw):
        seen.update(kw["env"])
        return subprocess.Popen([sys.executable, "-c", ""])
    monkeypatch.setattr(P, "subprocess", type("S", (), {"Popen": staticmethod(fake), "DEVNULL": -3, "STDOUT": -2}))
    parts.start("hermes")
    assert "TELEGRAM_BOT_TOKEN" not in seen


def test_start_all_order_and_optional_parts(parts, monkeypatch):
    calls = []
    monkeypatch.setattr(parts, "start", calls.append)
    monkeypatch.setattr(parts, "wait_up", lambda k: True)
    monkeypatch.setattr(parts, "missing_setup", lambda k: "no" if k in ("telegram", "discord") else "")
    parts.start_all()
    assert calls == ["ollama", "hermes", "library", "core", "avatar"]
    calls.clear()
    parts.set_tools(False)
    parts.start_all()
    assert "hermes" not in calls


def test_summary():
    st = {k: P.Status(P.OFF) for k in P.ORDER}
    assert summary(st) == ("Loji is off", "sleepy")
    st.update(core=P.Status(P.RUNNING), ollama=P.Status(P.RUNNING))
    assert summary(st)[0] == "Loji is on"
    assert "problem" in summary({**st, "telegram": P.Status(P.FAILED)})[0]


def test_voice_switch(root, parts, tmp_path):
    from clients.control.app import ControlApp
    app = ControlApp(root, parts, poll=False, style_file=tmp_path / "avatar.json")
    assert app.voice_var.get() is True
    app.voice_var.set(False)
    app.set_voice()
    assert parts.voice_on() is False and app.notice.cget("text") == ""
    app.voice_var.set(True)
    app.set_voice()
    assert parts.voice_on() is True and "Get voice" in app.notice.cget("text")
    app.quit = lambda: None
    app.closed.set()


def test_memory_window(root, parts, tmp_path):
    from clients.control.app import ControlApp, MemoryWindow
    app = ControlApp(root, parts, poll=False, style_file=tmp_path / "avatar.json")
    app.show_memory()
    assert "Start Loji first" in app.notice.cget("text")

    class Core:
        saved = [{"id": 1, "fact": "Timothy's cat is Mochi."}, {"id": 2, "fact": "Timothy hates coffee."}]

        def facts(self):
            return list(self.saved)

        def forget_fact(self, fact_id):
            self.saved = [f for f in self.saved if f["id"] != fact_id]
    win = MemoryWindow(app, Core())
    assert until(lambda: app.pump() or len(win.buttons) == 2)
    assert win.labels[0].cget("text") == "Timothy hates coffee."
    win.buttons[2].invoke()
    assert until(lambda: app.pump() or len(win.buttons) == 1) and win.labels[0].cget("text") == "Timothy's cat is Mochi."
    app.closed.set()
