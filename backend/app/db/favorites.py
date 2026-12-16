"""SQLite 收藏夹与题目快照。"""

from contextlib import closing
from pathlib import Path
import sqlite3

from pydantic import TypeAdapter

from backend.app.domain.favorites import DEFAULT_FOLDER_ID, DEFAULT_FOLDER_NAME, FavoriteQuestion

_FAVORITE = TypeAdapter(FavoriteQuestion)


class FavoriteStore:
    def __init__(self, database: Path) -> None:
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS favorite_folders (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS favorite_questions (
                    folder_id TEXT NOT NULL REFERENCES favorite_folders(id),
                    attempt_id TEXT NOT NULL,
                    snapshot TEXT NOT NULL,
                    saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (folder_id, attempt_id)
                );
            """)
            conn.execute("INSERT OR IGNORE INTO favorite_folders VALUES (?, ?)", (DEFAULT_FOLDER_ID, DEFAULT_FOLDER_NAME))

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def add(self, item: FavoriteQuestion) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("""
                INSERT INTO favorite_questions (folder_id, attempt_id, snapshot)
                VALUES (?, ?, ?) ON CONFLICT(folder_id, attempt_id) DO NOTHING
            """, (DEFAULT_FOLDER_ID, item.attempt_id, _FAVORITE.dump_json(item).decode("utf-8")))

    def remove(self, attempt_id: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM favorite_questions WHERE folder_id = ? AND attempt_id = ?",
                         (DEFAULT_FOLDER_ID, attempt_id))

    def contains(self, attempt_id: str) -> bool:
        with closing(self._connect()) as conn:
            return conn.execute("SELECT 1 FROM favorite_questions WHERE folder_id = ? AND attempt_id = ?",
                                (DEFAULT_FOLDER_ID, attempt_id)).fetchone() is not None

    def list(self) -> tuple[FavoriteQuestion, ...]:
        with closing(self._connect()) as conn:
            rows = conn.execute("""
                SELECT snapshot FROM favorite_questions WHERE folder_id = ?
                ORDER BY saved_at DESC, rowid DESC
            """, (DEFAULT_FOLDER_ID,)).fetchall()
        return tuple(_FAVORITE.validate_json(row[0]) for row in rows)
