"""Loji's own PostgreSQL server for the library: a private copy in data/postgres, no admin rights, no service.

PostgreSQL and pgvector come ready-built from conda-forge (the pgvector project itself has no Windows
download). It listens on this PC only, on its own port, and never touches another PostgreSQL.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

import httpx

# conda-forge builds pgvector for one PostgreSQL version per system
PACKAGES = {"nt": ("postgresql=16.15", "pgvector=0.8.6"), "posix": ("postgresql=18", "pgvector=0.8.6")}
_RELEASE = "https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-1/"
INSTALLER = {   # os.name -> (download, sha256)
    "nt": (_RELEASE + "micromamba-win-64.exe", "6435d25936a58e4c23c83429f5e9d925405929725a10107aa2c6b38527eadb79"),
    "posix": (_RELEASE + "micromamba-linux-64", "73ffc9f5294c552c6abf3c647a014e3076a19e6dccd01286302e923a1cba9d1d"),
}
USER = DATABASE = "loji"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class PostgresError(RuntimeError):
    pass


class Postgres:
    def __init__(self, folder: Path, port: int):
        self.folder, self.port = Path(folder), port
        self.server = self.folder / "server"
        self.data = self.folder / "db"
        self.password_file = self.folder / "password"
        self.log = self.folder / "postgres.log"

    def program(self, name: str) -> Path:
        return self.server / ("Library/bin" if os.name == "nt" else "bin") / (name + (".exe" if os.name == "nt" else ""))

    def installed(self) -> bool:
        return self.password_file.is_file() and (self.data / "PG_VERSION").is_file() and self.program("pg_ctl").is_file()

    def running(self) -> bool:
        if not (self.data / "postmaster.pid").is_file():
            return False
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                return True
        except OSError:
            return False

    def login(self, database: str = DATABASE) -> dict:
        """Arguments for psycopg.connect."""
        return {"host": "127.0.0.1", "port": self.port, "user": USER, "dbname": database,
                "password": self.password_file.read_text(encoding="ascii")}

    def _run(self, *command: str | Path, timeout: float = 120) -> None:
        # Output goes to a file, not a pipe: the server would keep a pipe open and this would never return.
        with tempfile.TemporaryFile() as out:
            try:
                r = subprocess.run([str(c) for c in command], stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, timeout=timeout, creationflags=NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise PostgresError(f"{Path(command[0]).stem} failed: {e}") from e
            if r.returncode:
                out.seek(0)
                said = out.read().decode("utf-8", "replace").strip()
                raise PostgresError(f"{Path(command[0]).stem} failed: {said[-600:]}")

    def start_command(self) -> list[str]:
        return [str(self.program("pg_ctl")), "start", "-w", "-t", "60", "-D", str(self.data), "-l", str(self.log)]

    def start(self) -> None:
        if not self.running():
            self._run(*self.start_command())

    def stop(self) -> None:
        if (self.data / "postmaster.pid").is_file():
            self._run(self.program("pg_ctl"), "stop", "-w", "-t", "30", "-m", "fast", "-D", self.data)

    # -- setup -----------------------------------------------------------------
    def install(self, say: Callable[[str], None] = print) -> None:
        """Download the server and make an empty database. Safe to run again; the data stays."""
        self.folder.mkdir(parents=True, exist_ok=True)
        if not self.program("pg_ctl").is_file():
            say("Downloading PostgreSQL and pgvector (about 55 MB)...")
            self._download()
        if not self.installed():
            say("Making the database...")
            self._make_database()
        self.start()
        import psycopg
        with psycopg.connect(**self.login("postgres"), autocommit=True, connect_timeout=10) as db:
            if not db.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DATABASE,)).fetchone():
                db.execute(f"CREATE DATABASE {DATABASE}")

    def _download(self) -> None:
        url, sha256 = INSTALLER[os.name]
        tool, cache = self.folder / ("micromamba" + (".exe" if os.name == "nt" else "")), self.folder / "downloads"
        try:
            try:
                r = httpx.get(url, follow_redirects=True, timeout=300)
                r.raise_for_status()
            except httpx.HTTPError as e:
                raise PostgresError(f"The download failed: {e}") from e
            if hashlib.sha256(r.content).hexdigest() != sha256:
                raise PostgresError("The downloaded installer isn't the file I expected, so I didn't run it.")
            tool.write_bytes(r.content)
            tool.chmod(0o755)
            shutil.rmtree(self.server, ignore_errors=True)    # left over from a download that broke off
            self._run(tool, "create", "-y", "--no-rc", "-r", cache, "-p", self.server,
                      "--override-channels", "-c", "conda-forge", *PACKAGES[os.name], timeout=1800)
        finally:
            tool.unlink(missing_ok=True)
            shutil.rmtree(cache, ignore_errors=True)

    def _make_database(self) -> None:
        if self.data.exists():
            if (self.data / "PG_VERSION").is_file() and self.password_file.is_file():
                return
            raise PostgresError(f"{self.data} is only half made. Delete that folder and run this again.")
        self.password_file.write_text(secrets.token_urlsafe(24), encoding="ascii")
        self.password_file.chmod(0o600)
        self._run(self.program("initdb"), "-D", self.data, "-U", USER, "--pwfile", self.password_file,
                  "--auth=scram-sha-256", "--encoding=UTF8", "--locale=C")
        with open(self.data / "postgresql.conf", "a", encoding="utf-8") as f:
            f.write(f"\n# Loji: this PC only, on a port of its own\nlisten_addresses = '127.0.0.1'\nport = {self.port}\n"
                    "unix_socket_directories = ''\nmax_connections = 20\n")
