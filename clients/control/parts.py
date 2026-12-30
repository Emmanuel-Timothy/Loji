"""The parts of Loji and how to check, start and stop each one (no UI here).

A part counts as running however it was started: servers are found by asking
their port, the chat window and the bots by their command line. So the
control window never starts a second copy of something started in a terminal.
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psutil
from dotenv import dotenv_values

from loji.config import Config, load_config
from loji.postgres import Postgres, PostgresError
from loji.switches import read_tools_switch, write_tools_switch
from loji.voice import read_voice_switch, write_voice_switch
from loji.voice.models import all_installed

ROOT = Path(__file__).resolve().parents[2]
# Taken before load_config() copies .env into os.environ. Children read .env
# themselves; above all Hermes must never inherit TELEGRAM_BOT_TOKEN or
# DISCORD_BOT_TOKEN, or it would start its own bot with it.
BASE_ENV = {k: v for k, v in os.environ.items() if k != "__PYVENV_LAUNCHER__"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

OFF, STARTING, RUNNING, STOPPING, FAILED, SETUP = "off", "starting", "running", "stopping", "failed", "setup"
ORDER = ("ollama", "library", "hermes", "core", "avatar", "telegram", "discord")
TITLES = {"ollama": "Model (Ollama)", "library": "Her library (PostgreSQL)", "hermes": "Web, PC and apps (Hermes)", "core": "Loji core",
          "avatar": "Chat window", "telegram": "Telegram bot", "discord": "Discord bot"}
RUNNING_DETAIL = {"avatar": "Open", "telegram": "Only answers you",
                  "discord": "Chat only. Friends can mention her in a server."}
MODULES = {"core": "loji", "avatar": "clients.avatar", "telegram": "clients.telegram",
           "discord": "clients.discord"}
START_LIMIT = {"ollama": 40, "library": 60, "hermes": 120, "core": 40, "avatar": 20, "telegram": 20, "discord": 20}  # seconds


class PartError(Exception):
    pass


@dataclass(frozen=True)
class Status:
    state: str
    detail: str = ""


def runs_module(cmdline: list[str], module: str) -> bool:
    """True for `python -m <module>` (but not one-off helpers such as --whoami)."""
    return any(a == "-m" and b == module for a, b in zip(cmdline, cmdline[1:])) and "--whoami" not in cmdline


def host_port(url: str) -> tuple[str, int]:
    u = urlsplit(url)
    host = u.hostname or "127.0.0.1"
    # "localhost" tries IPv6 first on Windows, which costs seconds per check
    return ("127.0.0.1" if host in ("localhost", "0.0.0.0") else host), u.port or 80


def last_line(path: Path) -> str:
    lines = [ln.strip() for ln in tail(path).splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


def tail(path: Path, size: int = 20000) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - size))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


class Parts:
    def __init__(self, cfg: Config | None = None, root: Path = ROOT, env: dict | None = None):
        self.cfg = cfg or load_config()
        self.root = root
        self.env = dict(BASE_ENV if env is None else env)
        self.log_dir = self.cfg.db_path.parent / "logs"
        self.procs: dict[str, subprocess.Popen] = {}
        self.phase: dict[str, tuple[str, float]] = {}   # key -> (starting|stopping, since)
        self.errors: dict[str, str] = {}
        self.locks = {k: threading.Lock() for k in ORDER}
        self.cancel_start = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=len(ORDER))
        self.urls = {"ollama": self.cfg.ollama_host, "hermes": self.cfg.hermes_url,
                     "core": f"http://{self.cfg.host}:{self.cfg.port}"}
        self.library = Postgres(self.cfg.postgres_dir, self.cfg.library_port)
        self.urls["library"] = f"postgresql://127.0.0.1:{self.cfg.library_port}"
        self.health = {"ollama": "/api/ps", "hermes": "/health", "core": "/health"}

    # -- the internet switch ---------------------------------------------------
    def tools_on(self) -> bool:
        switch = read_tools_switch(self.cfg.db_path)
        return self.cfg.agent_enabled if switch is None else switch

    def set_tools(self, on: bool) -> None:
        write_tools_switch(self.cfg.db_path, on)

    # -- the voice switch (shared with the chat window) --------------------------
    def voice_on(self) -> bool:
        return read_voice_switch(self.cfg.voice_switch)

    def set_voice(self, on: bool) -> None:
        write_voice_switch(self.cfg.voice_switch, on)

    def voice_installed(self) -> bool:
        return all_installed(self.cfg.voice_dir)

    # -- looking ---------------------------------------------------------------
    def log_path(self, key: str) -> Path:
        return self.log_dir / f"{key}.log"

    def missing_setup(self, key: str) -> str:
        env = {**dotenv_values(self.root / ".env"), **self.env}
        if key == "ollama" and not self.ollama_exe():
            return "Ollama is not installed"
        if key == "hermes":
            if not self.hermes_exe():
                return "Hermes is not installed, see docs/hermes-setup.md"
            if not env.get("HERMES_API_KEY"):
                return "Needs HERMES_API_KEY in .env, see docs/hermes-setup.md"
        if key == "library":
            if not self.cfg.library_enabled:
                return "Turned off in config.yaml"
            if self.cfg.database_url:
                return "Uses your own PostgreSQL server"
            if not self.library.installed():
                return "Not set up yet, see docs/library.md"
        if key == "telegram":
            need = [n for n in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_USER_ID") if not env.get(n)]
            if need:
                return f"Needs {' and '.join(need)} in .env, see docs/telegram.md"
        if key == "discord":
            need = [n for n in ("DISCORD_BOT_TOKEN", "DISCORD_OWNER_IDS") if not env.get(n)]
            if need:
                return f"Needs {' and '.join(need)} in .env, see docs/discord.md"
        return ""

    def ollama_exe(self) -> str | None:
        return self._exe("ollama", "Programs/Ollama/ollama.exe")

    def hermes_exe(self) -> str | None:
        return self._exe("hermes", "hermes/bin/hermes.exe")

    def _exe(self, name: str, in_local_appdata: str) -> str | None:
        found = shutil.which(name, path=self.env.get("PATH"))
        guess = Path(self.env.get("LOCALAPPDATA", "")) / in_local_appdata
        return found or (str(guess) if guess.is_file() else None)

    def port_open(self, key: str) -> bool:
        try:
            with socket.create_connection(host_port(self.urls[key]), timeout=0.5):
                return True
        except OSError:
            return False

    def ask(self, key: str) -> dict | None:
        """The server's own status JSON; None if it doesn't answer like the part we expect."""
        if key == "library":        # doesn't speak HTTP
            return {} if self.library.running() else None
        host, port = host_port(self.urls[key])
        try:
            r = httpx.get(f"http://{host}:{port}{self.health[key]}", timeout=12, trust_env=False)
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        if r.status_code != 200 or not isinstance(data, dict):
            return None
        expected = {"ollama": "models", "core": "emotions", "hermes": "status"}[key]
        return data if expected in data else None

    def processes(self, key: str) -> list[psutil.Process]:
        found = []
        for p in psutil.process_iter(["name"]):
            if not (p.info["name"] or "").lower().startswith("python"):
                continue
            try:
                if runs_module(p.cmdline(), MODULES[key]):
                    found.append(p)
            except psutil.Error:
                continue
        return found

    def is_up(self, key: str) -> bool:
        return self.port_open(key) if key in self.urls else bool(self.processes(key))

    def _running_detail(self, key: str, data: dict) -> str:
        if key == "ollama":
            for m in data["models"]:
                size, vram = m.get("size") or 0, m.get("size_vram") or 0
                where = "on the GPU" if size and vram >= size else f"{100 * vram // size if size else 0}% on the GPU"
                return f"{m.get('name', 'model')} loaded, {where}"
            return "Model is resting. The next reply takes longer while it loads."
        if key == "library":
            return "Ready to search your documents"
        if key == "core":
            if data.get("tools_enabled") != self.tools_on():
                return "Stop and start this part to apply the internet switch"
            return f"Using {data.get('model')}"
        return "Ready" if self.tools_on() else "Running, but the internet switch is off"

    def _look(self, key: str) -> Status:
        phase, since = self.phase.get(key, ("", 0.0))
        if phase == STOPPING:
            return Status(STOPPING, "Stopping")
        proc = self.procs.get(key)
        code = proc.poll() if proc else None
        if key in self.urls:
            up = self.port_open(key)
            data = self.ask(key) if up else None
        else:
            up = bool(self.processes(key))
            data = {}
        if self.phase.get(key, ("",))[0] == STOPPING or self.procs.get(key) is not proc:
            # started or stopped while we were looking: what we saw is already out of date
            now = self.phase.get(key, (OFF,))[0]
            return Status(now, {STOPPING: "Stopping", STARTING: "Starting"}.get(now, "Off"))
        if up and data is not None:
            if phase == STARTING:
                self.phase.pop(key, None)
            self.errors.pop(key, None)
            if key in self.urls:
                return Status(RUNNING, self._running_detail(key, data))
            return Status(RUNNING, RUNNING_DETAIL[key])
        if code is not None:
            self.procs.pop(key, None)
            self.phase.pop(key, None)
            if code:
                self.errors[key] = last_line(self.log_path(key)) or (
                    "Another program closed it. Press Start to open it again." if code == signal.SIGTERM
                    else f"Stopped with code {code}")
        elif phase == STARTING:
            if time.monotonic() - since < START_LIMIT[key]:
                return Status(STARTING, "Starting")
            self.phase.pop(key, None)
            self.errors[key] = "Took too long to start. Open its log for the reason."
        if up:
            return Status(FAILED, f"Port {host_port(self.urls[key])[1]} is in use, but it isn't answering properly")
        if key in self.errors:
            return Status(FAILED, self.errors[key])
        missing = self.missing_setup(key)
        return Status(SETUP, missing) if missing else Status(OFF, "Off")

    def snapshot(self) -> dict[str, Status]:
        return dict(zip(ORDER, self.pool.map(self._look, ORDER)))

    # -- starting --------------------------------------------------------------
    def command(self, key: str) -> list[str]:
        if key == "ollama":
            return [self.ollama_exe() or "ollama", "serve"]
        if key == "library":
            return self.library.start_command()
        if key == "hermes":
            return [self.hermes_exe() or "hermes", "gateway"]
        python = Path(sys.executable).with_name("python.exe" if os.name == "nt" else Path(sys.executable).name)
        return [str(python), "-m", MODULES[key]]

    def start(self, key: str) -> None:
        with self.locks[key]:
            proc = self.procs.get(key)
            if self.is_up(key) or (proc and proc.poll() is None):
                return
            missing = self.missing_setup(key)
            if missing:
                raise PartError(missing)
            self.errors.pop(key, None)
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self.phase[key] = (STARTING, time.monotonic())
            env = {**self.env, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
            try:
                with open(self.log_path(key), "wb") as log:
                    self.procs[key] = subprocess.Popen(
                        self.command(key), cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                        stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            except OSError as e:
                self.phase.pop(key, None)
                self.errors[key] = str(e)
                raise PartError(f"Could not start {TITLES[key]}: {e}") from e

    def wait_up(self, key: str) -> bool:
        end = time.monotonic() + START_LIMIT[key]
        while time.monotonic() < end and not self.cancel_start.is_set():
            if self.port_open(key) and self.ask(key) is not None:
                return True
            proc = self.procs.get(key)
            if proc and proc.poll() is not None:
                return False
            time.sleep(0.4)
        return False

    def start_all(self) -> None:
        """Everything that is set up, in the order they need each other."""
        self.cancel_start.clear()
        self.start("ollama")
        if self.tools_on() and not self.missing_setup("hermes"):
            self.start("hermes")
        if not self.wait_up("ollama") and not self.cancel_start.is_set():
            raise PartError("Ollama did not start, so Loji has no model to talk with. Open its log for the reason.")
        if not self.cancel_start.is_set() and not self.missing_setup("library"):
            self.start("library")
            self.wait_up("library")        # without it she just can't look in the documents
        for key in ("core", "avatar", "telegram", "discord"):
            if self.cancel_start.is_set():
                return
            if key in ("telegram", "discord") and self.missing_setup(key):
                continue
            self.start(key)
            if key == "core" and not self.wait_up("core") and not self.cancel_start.is_set():
                raise PartError("Loji core did not start. Open its log for the reason.")

    # -- stopping --------------------------------------------------------------
    def _listeners(self, key: str) -> list[psutil.Process]:
        """Processes serving this part's port, only if they really are that part."""
        port, found = host_port(self.urls[key])[1], []
        for c in psutil.net_connections(kind="tcp"):
            if c.status != psutil.CONN_LISTEN or c.laddr.port != port or not c.pid:
                continue
            try:
                p = psutil.Process(c.pid)
                cmd = p.cmdline()
                ours = {"ollama": p.name().lower().startswith("ollama"),
                        "core": runs_module(cmd, "loji"),
                        "hermes": "hermes" in " ".join(cmd).lower()}[key]
                if ours:
                    found.append(p)
                    parent = p.parent()  # the tray app would start the server again
                    if key == "ollama" and parent and parent.name().lower() == "ollama app.exe":
                        found.insert(0, parent)
            except psutil.Error:
                continue
        return found

    def stop(self, key: str) -> None:
        with self.locks[key]:
            self.phase[key] = (STOPPING, time.monotonic())
            try:
                proc = self.procs.pop(key, None)
                if key == "hermes" and self.port_open(key):
                    self._hermes_stop()
                if key == "library":
                    try:
                        self.library.stop()
                    except PostgresError as e:
                        raise PartError(f"Could not stop the library. {e}") from e
                    return
                targets = self._listeners(key) if key in self.urls else self.processes(key)
                if proc and proc.poll() is None:
                    try:
                        targets.append(psutil.Process(proc.pid))
                    except psutil.Error:
                        pass
                kill_trees(targets)
                self.errors.pop(key, None)
                if self.is_up(key):
                    raise PartError(f"{TITLES[key]} is still running. Another program may be using its port.")
            finally:
                self.phase.pop(key, None)

    def _hermes_stop(self) -> None:
        """Ask Hermes to shut down cleanly; stop() ends it if it doesn't."""
        try:
            subprocess.run([self.hermes_exe() or "hermes", "gateway", "stop", "-y"], cwd=self.root, env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=30, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def stop_all(self) -> None:
        """Stop Loji. Ollama started elsewhere keeps running, but gives the GPU memory back."""
        self.cancel_start.set()
        ollama = self.procs.get("ollama")
        problems = []
        for key in ("discord", "telegram", "avatar", "core", "hermes", "library"):
            try:
                self.stop(key)
            except PartError as e:
                problems.append(str(e))
        if ollama and ollama.poll() is None:
            self.stop("ollama")
        else:
            self.unload_model()
        if problems:
            raise PartError(" ".join(problems))

    def unload_model(self) -> None:
        if not self.port_open("ollama"):
            return
        host, port = host_port(self.urls["ollama"])
        for m in (self.ask("ollama") or {}).get("models", []):
            name = m.get("name", "")
            if name in (self.cfg.model_name, self.cfg.vision_model, self.cfg.library_model) or "loji" in name:
                try:
                    httpx.post(f"http://{host}:{port}/api/generate", json={"model": name, "keep_alive": 0},
                               timeout=10, trust_env=False)
                except httpx.HTTPError:
                    pass


def kill_trees(roots: list[psutil.Process]) -> None:
    procs: dict[int, psutil.Process] = {}
    for root in roots:
        try:
            for p in [root, *root.children(recursive=True)]:
                procs[p.pid] = p
        except psutil.Error:
            continue
    for p in procs.values():
        try:
            p.terminate()
        except psutil.Error:
            pass
    psutil.wait_procs(list(procs.values()), timeout=8)
