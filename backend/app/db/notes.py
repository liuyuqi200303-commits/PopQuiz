"""在 SQLite 中管理已导入的笔记及片段。"""

from __future__ import annotations

from contextlib import closing
from dataclasses import astuple
import hashlib
import json
from pathlib import Path
import sqlite3

from backend.app.domain.notes import NoteChunk, NoteExcerpt, NoteSummary


def _load_excerpts(conn: sqlite3.Connection, note_id: str | None = None) -> tuple[NoteExcerpt, ...]:
    rows = conn.execute("""
        SELECT n.id || ':' || e.position, n.name, e.heading, e.first_line, e.last_line, e.text, e.page
        FROM note_excerpts e JOIN notes n ON n.id = e.note_id
        WHERE ? IS NULL OR n.id = ?
        ORDER BY n.rowid DESC, e.position
    """, (note_id, note_id))
    return tuple(NoteExcerpt(*row) for row in rows)


def read_only_excerpts(database: Path) -> tuple[NoteExcerpt, ...]:
    """外部检索不执行建库、迁移或向量缓存写入。"""
    if not database.is_file():
        return ()
    uri = database.absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn:
        return _load_excerpts(conn)


class NoteStore:
    def __init__(self, database: Path) -> None:
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS notes (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, chunk_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS note_excerpts (
                    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL,
                    heading TEXT NOT NULL, first_line INTEGER NOT NULL,
                    last_line INTEGER NOT NULL, text TEXT NOT NULL, page INTEGER,
                    PRIMARY KEY (note_id, position)
                );
                CREATE TABLE IF NOT EXISTS note_embeddings (
                    note_id TEXT NOT NULL, position INTEGER NOT NULL,
                    model_key TEXT NOT NULL, vector TEXT NOT NULL,
                    PRIMARY KEY (note_id, position, model_key),
                    FOREIGN KEY (note_id, position) REFERENCES note_excerpts(note_id, position) ON DELETE CASCADE
                );
            """)
            conn.execute("BEGIN IMMEDIATE")
            if not any(column[1] == "page" for column in conn.execute("PRAGMA table_info(note_excerpts)")):
                conn.execute("ALTER TABLE note_excerpts ADD COLUMN page INTEGER")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def add(
        self, name: str, text: str, chunks: list[NoteChunk],
    ) -> tuple[NoteSummary, bool]:
        note_id = hashlib.sha256(f"{name}\0{text}".encode("utf-8")).hexdigest()
        with closing(self._connect()) as conn, conn:
            inserted = conn.execute(
                "INSERT INTO notes VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING", (note_id, name, len(chunks)),
            ).rowcount == 1
            if inserted:
                conn.execute("DELETE FROM notes WHERE name = ? AND id != ?", (name, note_id))
                conn.executemany(
                    "INSERT INTO note_excerpts (note_id, position, heading, first_line, last_line, text, page) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ((note_id, number, *astuple(chunk)) for number, chunk in enumerate(chunks, start=1)),
                )
        return NoteSummary(note_id, name, len(chunks)), inserted

    def list(self) -> tuple[NoteSummary, ...]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT id, name, chunk_count FROM notes ORDER BY rowid DESC").fetchall()
        return tuple(NoteSummary(*row) for row in rows)

    def delete(self, note_id: str) -> bool:
        with closing(self._connect()) as conn, conn:
            return conn.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount == 1

    def excerpts(self, note_id: str | None = None) -> tuple[NoteExcerpt, ...]:
        with closing(self._connect()) as conn:
            return _load_excerpts(conn, note_id)

    def embeddings(self, model_key: str) -> dict[str, list[float]]:
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT note_id || ':' || position, vector FROM note_embeddings WHERE model_key = ?
            """, (model_key,)).fetchall()
        return {key: json.loads(value) for key, value in rows}

    def save_embeddings(self, model_key: str, vectors: dict[str, list[float]]) -> None:
        with closing(self._connect()) as conn, conn:
            conn.executemany("""
                INSERT INTO note_embeddings (note_id, position, model_key, vector)
                SELECT note_id, position, ?, ? FROM note_excerpts WHERE note_id = ? AND position = ?
                ON CONFLICT(note_id, position, model_key) DO NOTHING
            """, (
                (model_key, json.dumps(vector, separators=(",", ":")), *key.rsplit(":", 1))
                for key, vector in vectors.items()
            ))
