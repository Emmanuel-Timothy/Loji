"""Her library: finds the parts of Timothy's own documents that fit a message (RAG).

A folder of documents is read into passages. A small embedding model in Ollama (on the CPU, so the GPU stays
free for the main model) turns each passage into a vector, and PostgreSQL with pgvector finds the closest ones.
The database is only an index: the documents stay where they are, and it can be rebuilt from them.

  python -m loji.library setup            # once: PostgreSQL, pgvector and the embedding model
  python -m loji.library search "..."     # what she would find, with scores
"""
from __future__ import annotations

import logging
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from .attachments import AttachmentError, parse
from .config import Config
from .llm import LLMError, OllamaClient
from .postgres import Postgres, PostgresError

log = logging.getLogger("uvicorn.error")

KINDS = {".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".md", ".markdown", ".rst", ".csv", ".tex"}
WITH_PLACES = {".pdf", ".pptx", ".xlsx"}      # parse() marks their pages, slides and sheets
MAX_FILE = 200 * 2**20
MAX_CHARS = 5_000_000                         # per document, about 2000 pages
DIMENSIONS = 1024
BATCH = 4                                     # small, so a question never waits long behind it
RESCAN_SECONDS = 60
NEAREST = 20
ASKED_EXTRA = 0.12                            # how much lower the bar is when he names his notes himself
CLOUD_ONLY = 0x400000                         # Windows: reading this file would download it (OneDrive)

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS settings (key text PRIMARY KEY, value text NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    path        text NOT NULL UNIQUE,         -- inside the library folder
    size        bigint NOT NULL,
    modified    bigint NOT NULL,              -- nanoseconds
    note        text NOT NULL DEFAULT '',     -- what was left out
    error       text NOT NULL DEFAULT '',     -- why it couldn't be read
    added_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS passages (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    place       text NOT NULL,                -- "page 3", or '' when the file has no pages
    content     text NOT NULL,
    embedding   vector({DIMENSIONS}) NOT NULL
);
CREATE INDEX IF NOT EXISTS passages_document ON passages(document_id);
CREATE INDEX IF NOT EXISTS passages_embedding ON passages USING hnsw (embedding vector_cosine_ops);
"""


class LibraryError(RuntimeError):
    """The library can't be used right now; the text says why."""


@dataclass(frozen=True)
class Passage:
    path: str
    place: str
    content: str
    similarity: float

    @property
    def source(self) -> str:
        return f"{self.path}, {self.place}" if self.place else self.path


# ---- documents into passages -----------------------------------------------------
_PLACE_RE = re.compile(r"^\[((?:page|slide|sheet) [^\]\n]+)\]$", re.MULTILINE)


def _pieces(text: str) -> Iterator[str]:
    """Parts of about 350 tokens, cut at a paragraph, line or sentence, with a little overlap."""
    size = 1150 if sum(c < "\u2e80" for c in text) > len(text) * 0.7 else 350     # Chinese: a token per character
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            for mark in ("\n\n", "\n", "。", ". ", " "):
                cut = text.rfind(mark, start + size // 2, end)
                if cut > 0:
                    end = cut + len(mark)
                    break
        piece = text[start:end].strip()
        if piece:
            yield piece
        if end == len(text):
            return
        start = end - size // 8
        space = text.find(" ", start, end)
        if size == 1150 and space > 0:
            start = space + 1


def passages(text: str, places: bool) -> list[tuple[str, str]]:
    """[(place, passage)]"""
    text = text.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")   # PostgreSQL takes neither
    if not places:
        return [("", p) for p in _pieces(text)]
    parts = _PLACE_RE.split(text)       # text, place, text, place, text...
    return [(place, p) for place, part in zip(["", *parts[1::2]], parts[::2]) for p in _pieces(part.strip())]


def find_files(folder: Path) -> dict[str, tuple[int, int]]:
    """{path inside the folder: (size, modified)}"""
    found = {}
    for here, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith((".", "__")) and d != "node_modules"]
        for name in names:
            path = Path(here, name)
            if path.suffix.lower() not in KINDS or name.startswith((".", "~$")):
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            if not getattr(st, "st_file_attributes", 0) & CLOUD_ONLY:
                found[path.relative_to(folder).as_posix()] = (st.st_size, st.st_mtime_ns)
    return found


# ---- questions ---------------------------------------------------------------------
_ASKS_LIBRARY_RE = re.compile(
    r"\b(?:my|our|the|your) (?:\w+ )?(?:notes?|documents?|docs|pdfs?|library|slides|textbooks?|study material|files)\b"
    r"|\b(?:catatan|dokumen|materi|berkas|perpustakaan|pdf|slide|modul)(?:ku|mu|nya| (?:aku|saya|gue|kuliah|kamu))\b"
    r"|(?:我的|你的).{0,4}(?:笔记|文档|文件|资料|课件|资料库)|资料库", re.IGNORECASE)
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{3,}[A-Za-z0-9]")


def asks_library(message: str) -> bool:
    """He names his own notes or documents."""
    return bool(_ASKS_LIBRARY_RE.search(message))


def worth_searching(message: str) -> bool:
    return len(re.findall(r"[\u4e00-\u9fff]", message)) >= 4 or len(re.findall(r"\w+", message)) >= 3 or bool(names_in(message))


def names_in(message: str) -> list[str]:
    """Codes such as CVE-2021-44228, T1059 or INV-2231. Embeddings are bad at those, so they are looked up as text."""
    return [w for w in _ID_RE.findall(message) if re.search(r"\d", w) and re.search(r"[A-Za-z]", w)][:5]


class Library:
    def __init__(self, cfg: Config, llm: OllamaClient, chatting: Callable[[], bool] = lambda: False):
        self.cfg, self.llm, self.chatting = cfg, llm, chatting
        self.folder = cfg.library_folder
        self.server = Postgres(cfg.postgres_dir, cfg.library_port)
        self.wake, self.stopped = threading.Event(), threading.Event()
        self.scanning = threading.Lock()
        self.thread: threading.Thread | None = None
        self.problem = ""        # why the last look through the folder stopped
        self.reading = ""        # the document she is reading now
        self.waiting = 0         # documents left to read

    def set_up(self) -> bool:
        return self.cfg.library_enabled and bool(self.cfg.database_url or self.server.installed())

    def connect(self):
        try:
            import psycopg
        except ImportError:
            raise LibraryError("psycopg is missing. Run: python -m pip install -r requirements.txt") from None
        try:
            if self.cfg.database_url:
                return psycopg.connect(self.cfg.database_url, connect_timeout=3)
            return psycopg.connect(**self.server.login(), connect_timeout=3)
        except (psycopg.Error, OSError) as e:
            raise LibraryError(f"PostgreSQL isn't answering: {e}") from e

    # -- finding ---------------------------------------------------------------
    def search(self, question: str, asked: bool = False) -> list[Passage]:
        """The passages that fit, best first. `asked`: he named his notes, so weaker matches count too."""
        import psycopg
        vector = str(self.llm.embed([question], query=True)[0])
        lowest = self.cfg.library_min_similarity - (ASKED_EXTRA if asked else 0)
        names = names_in(question)
        columns = "d.path, p.place, p.content, 1 - (p.embedding <=> %s::vector) AS similarity"
        tables = "passages p JOIN documents d ON d.id = p.document_id"
        try:
            with self.connect() as db:
                rows = []
                if names:
                    rows = db.execute(
                        f"SELECT {columns} FROM {tables} WHERE EXISTS (SELECT 1 FROM unnest(%s::text[]) n "
                        "WHERE strpos(lower(p.content), lower(n)) > 0) ORDER BY similarity DESC LIMIT %s",
                        (vector, names, self.cfg.library_passages)).fetchall()
                rows += [r for r in db.execute(
                    f"SELECT {columns} FROM {tables} ORDER BY p.embedding <=> %s::vector LIMIT %s",
                    (vector, vector, NEAREST)).fetchall() if r[3] >= lowest]
        except psycopg.Error as e:
            raise LibraryError(f"Searching the library failed: {e}") from e
        return [Passage(*r) for r in dict.fromkeys(rows)][:self.cfg.library_passages]

    # -- reading ---------------------------------------------------------------
    def prepare(self) -> None:
        """Tables, and a fresh start when the embedding model changed (its vectors can't be compared)."""
        import psycopg
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            with self.connect() as db:
                db.execute("SET client_min_messages = warning")
                db.execute(SCHEMA)
                old = db.execute("SELECT value FROM settings WHERE key = 'model'").fetchone()
                if old != (self.cfg.library_model,):
                    db.execute("DELETE FROM documents")
                    db.execute("INSERT INTO settings VALUES ('model', %s) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                               (self.cfg.library_model,))
        except psycopg.Error as e:
            raise LibraryError(f"The library database isn't usable: {e}") from e

    def scan(self) -> None:
        """Bring the index up to date with the folder."""
        with self.scanning:
            self.prepare()
            files = find_files(self.folder)
            with self.connect() as db:
                known = {p: (s, m) for p, s, m in db.execute("SELECT path, size, modified FROM documents")}
                gone = [p for p in known if p not in files]
                if gone:
                    db.execute("DELETE FROM documents WHERE path = ANY(%s)", (gone,))
            todo = [p for p in sorted(files) if known.get(p) != files[p]]
            busy = []
            try:
                for i, path in enumerate(todo):
                    self.waiting, self.reading = len(todo) - i, path
                    try:
                        self._read(path, *files[path])
                    except OSError as e:        # open in Word, or still being copied: try again next time
                        busy.append(f"{path} ({e.strerror or e})")
                    if self.stopped.is_set():
                        return
            finally:
                self.waiting, self.reading = 0, ""
            self.problem = "Couldn't open yet: " + ", ".join(busy[:3]) if busy else ""

    def _read(self, path: str, size: int, modified: int) -> None:
        file, note, error, parts = self.folder / path, "", "", []
        try:
            if size > MAX_FILE:
                raise AttachmentError(f"It is bigger than {MAX_FILE // 2**20} MB.")
            parsed = parse(file.name, file.read_bytes(), max_scans=0, max_chars=MAX_CHARS)
            note = parsed.note
            parts = passages(parsed.text, file.suffix.lower() in WITH_PLACES)
        except AttachmentError as e:
            error = str(e)
            if file.suffix.lower() == ".pdf" and "any text" in error:
                error = "It only has scanned pages, and I can't search those."
        vectors = []
        for i in range(0, len(parts), BATCH):
            while self.chatting() and not self.stopped.wait(0.3):
                pass
            if self.stopped.is_set():
                return
            vectors += self.llm.embed([f"{file.stem}\n{text}" for _, text in parts[i:i + BATCH]])
        with self.connect() as db:      # all of it or nothing
            db.execute("DELETE FROM documents WHERE path = %s", (path,))
            doc = db.execute("INSERT INTO documents (path, size, modified, note, error) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                             (path, size, modified, note, error)).fetchone()[0]
            with db.cursor() as cur:
                cur.executemany("INSERT INTO passages (document_id, place, content, embedding) VALUES (%s, %s, %s, %s::vector)",
                                [(doc, place, text, str(v)) for (place, text), v in zip(parts, vectors)])

    def status(self) -> dict:
        out = {"set_up": self.set_up(), "folder": str(self.folder), "problem": self.problem,
               "reading": self.reading, "waiting": self.waiting, "documents": []}
        if out["set_up"]:
            import psycopg
            try:
                with self.connect() as db:
                    out["documents"] = [dict(zip(("path", "note", "error", "passages"), r)) for r in db.execute(
                        "SELECT d.path, d.note, d.error, count(p.id) FROM documents d LEFT JOIN passages p "
                        "ON p.document_id = d.id GROUP BY d.id ORDER BY lower(d.path)")]
            except (LibraryError, psycopg.Error) as e:
                out["problem"] = str(e)
        return out

    # -- in the background -------------------------------------------------------
    def start(self) -> None:
        if self.cfg.library_enabled:
            self.thread = threading.Thread(target=self._run, name="library", daemon=True)
            self.thread.start()

    def _run(self) -> None:
        started = False
        while not self.stopped.is_set():
            if self.set_up():
                before = self.problem
                try:
                    if not started and not self.cfg.database_url:
                        self.server.start()      # once: the control window may stop it later on purpose
                    started = True
                    self.scan()
                except (LibraryError, LLMError, PostgresError) as e:
                    self.problem = str(e)
                    if self.problem != before:
                        log.warning("Library: %s", e)
                except Exception as e:
                    log.exception("Library: could not look through the folder")
                    self.problem = f"{type(e).__name__}: {e}"
            self.wake.wait(RESCAN_SECONDS)
            self.wake.clear()

    def close(self) -> None:
        self.stopped.set()
        self.wake.set()
        if self.thread:
            self.thread.join(10)


def main() -> None:
    from .config import load_config
    cfg = load_config()
    llm = OllamaClient(cfg)
    library = Library(cfg, llm)
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if command == "setup":
            if not cfg.database_url:
                library.server.install()
            library.prepare()
            print(f"Downloading the embedding model {cfg.library_model} (once)...")
            llm.pull(cfg.library_model)
            print(f"Done. Put documents in {library.folder}. Loji reads new ones within a minute while she is on.")
        elif command == "search" and len(sys.argv) > 2:
            question = " ".join(sys.argv[2:])
            for p in library.search(question, asks_library(question)) or ["Nothing fits."]:
                print(p if isinstance(p, str) else f"{p.similarity:.2f}  {p.source}\n      {p.content[:200]!r}")
        else:
            sys.exit(__doc__)
    except (LibraryError, LLMError, PostgresError) as e:
        sys.exit(f"That didn't work: {e}")


if __name__ == "__main__":
    main()
