"""SQLite storage: chat history and long-term facts."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT    NOT NULL,
    role        TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    content     TEXT    NOT NULL,
    emotion     TEXT,
    reasoning   TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS pending_actions (
    run_id      TEXT    PRIMARY KEY,
    session_id  TEXT    NOT NULL,
    request_id  TEXT    NOT NULL,
    generation  INTEGER,
    summary     TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS attachments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER NOT NULL,
    name        TEXT    NOT NULL,
    kind        TEXT    NOT NULL,
    text        TEXT    NOT NULL,
    note        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_attachments_message ON attachments(message_id);
CREATE TABLE IF NOT EXISTS file_checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER NOT NULL,
    report      TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS app_requests (
    id          TEXT    PRIMARY KEY,
    payload     TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS app_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tool        TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS facts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fact        TEXT    NOT NULL UNIQUE,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
"""


class Store:
    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # history
    def add_message(self, session_id: str, role: str, content: str,
                    emotion: str | None = None, reasoning: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO messages (session_id, role, content, emotion, reasoning) VALUES (?, ?, ?, ?, ?)",
            (session_id, role, content, emotion, reasoning),
        )
        self.conn.commit()
        return cur.lastrowid

    def recent_messages(self, session_id: str, limit: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, role, content, emotion, created_at FROM messages "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # files and pictures: only their text is kept, never the file itself
    def add_attachments(self, message_id: int, items: list) -> None:
        self.conn.executemany(
            "INSERT INTO attachments (message_id, name, kind, text, note) VALUES (?, ?, ?, ?, ?)",
            [(message_id, a.name, a.kind, a.text, a.note) for a in items])
        self.conn.commit()

    def attachments_for(self, message_ids: list[int]) -> dict[int, list[dict]]:
        out: dict[int, list[dict]] = {}
        marks = ",".join("?" * len(message_ids))
        for r in self.conn.execute(f"SELECT message_id, name, kind, text, note FROM attachments "
                                   f"WHERE message_id IN ({marks}) ORDER BY id", message_ids):
            out.setdefault(r["message_id"], []).append(dict(r))
        return out

    # what the safety check found in those files, for "is it safe?" one message later
    def add_file_checks(self, message_id: int, reports: list[dict]) -> None:
        self.conn.executemany("INSERT INTO file_checks (message_id, report) VALUES (?, ?)",
                              [(message_id, json.dumps(r)) for r in reports])
        self.conn.commit()

    def file_checks(self, message_id: int) -> list[dict]:
        return [json.loads(r["report"]) for r in self.conn.execute(
            "SELECT report FROM file_checks WHERE message_id = ? ORDER BY id", (message_id,))]

    def clear_session(self, session_id: str) -> int:
        for table in ("attachments", "file_checks"):
            self.conn.execute(f"DELETE FROM {table} WHERE message_id IN "
                              "(SELECT id FROM messages WHERE session_id = ?)", (session_id,))
        cur = self.conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        self.conn.commit()
        return cur.rowcount

    # pending approvals (Hermes runs parked on a dangerous action)
    def save_pending(self, session_id: str, run_id: str, approval: dict) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO pending_actions (run_id, session_id, request_id, generation, summary) "
            "VALUES (?, ?, ?, ?, ?)",
            (run_id, session_id, str(approval["request_id"]), approval.get("execution_generation"),
             approval["summary"]),
        )
        self.conn.commit()

    def get_pending(self, run_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM pending_actions WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_pending(self, session_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM pending_actions WHERE session_id = ? ORDER BY created_at", (session_id,))]

    def delete_pending(self, run_id: str) -> None:
        self.conn.execute("DELETE FROM pending_actions WHERE run_id = ?", (run_id,))
        self.conn.commit()

    # things to do in an app that need an OK (written by loji/apps.py, which runs under Hermes)
    def add_app_request(self, request_id: str, payload: dict) -> None:
        self.conn.execute("INSERT INTO app_requests (id, payload) VALUES (?, ?)", (request_id, json.dumps(payload)))
        self.conn.commit()

    def waiting_app_request(self) -> tuple[str, dict] | None:
        """The newest request nobody was asked about yet. Old ones are leftovers of a run that broke off."""
        row = self.conn.execute(
            "SELECT id, payload FROM app_requests WHERE created_at > datetime('now', '-10 minutes') "
            "AND id NOT IN (SELECT run_id FROM pending_actions) ORDER BY created_at DESC, rowid DESC").fetchone()
        return (row["id"], json.loads(row["payload"])) if row else None

    def take_app_request(self, request_id: str) -> dict | None:
        """Read and delete, so it can never run twice."""
        row = self.conn.execute("SELECT payload FROM app_requests WHERE id = ?", (request_id,)).fetchone()
        cur = self.conn.execute("DELETE FROM app_requests WHERE id = ?", (request_id,))
        self.conn.commit()
        return json.loads(row["payload"]) if row and cur.rowcount else None

    def drop_unasked_app_requests(self) -> None:
        self.conn.execute("DELETE FROM app_requests WHERE id NOT IN (SELECT run_id FROM pending_actions)")
        self.conn.commit()

    # every use of an app tool, so the core can tell doing from saying
    def log_app_call(self, tool: str) -> None:
        self.conn.execute("INSERT INTO app_calls (tool) VALUES (?)", (tool,))
        self.conn.execute("DELETE FROM app_calls WHERE created_at < datetime('now', '-1 day')")
        self.conn.commit()

    def last_app_call(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM app_calls").fetchone()[0]

    def app_calls_since(self, last: int) -> set[str]:
        return {r["tool"] for r in self.conn.execute("SELECT tool FROM app_calls WHERE id > ?", (last,))}

    # facts
    def add_fact(self, fact: str) -> int:
        cur = self.conn.execute("INSERT OR IGNORE INTO facts (fact) VALUES (?)", (fact.strip(),))
        self.conn.commit()
        if cur.lastrowid and cur.rowcount:
            return cur.lastrowid
        return self.conn.execute("SELECT id FROM facts WHERE fact = ?", (fact.strip(),)).fetchone()[0]

    def list_facts(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT id, fact, created_at FROM facts ORDER BY id")]

    def delete_fact(self, fact_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
        self.conn.commit()
        return cur.rowcount > 0
