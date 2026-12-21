"""SQLite 单用户设置存储。"""

from contextlib import closing
from pathlib import Path
import sqlite3

from backend.app.domain.settings import DEFAULT_DAILY_MINUTES, PracticeSettings
from backend.app.domain.skills import normalize_skill_id


class SettingsStore:
    def __init__(self, database: Path) -> None:
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS practice_settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    goal TEXT NOT NULL,
                    min_minutes INTEGER NOT NULL,
                    max_minutes INTEGER NOT NULL,
                    enabled INTEGER NOT NULL,
                    focus TEXT NOT NULL DEFAULT '',
                    hybrid_retrieval INTEGER NOT NULL DEFAULT 0,
                    exercise_type TEXT NOT NULL DEFAULT 'standard',
                    code_topic TEXT NOT NULL DEFAULT 'random'
                )
            """)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(practice_settings)")}
            if "focus" not in columns:
                connection.execute("ALTER TABLE practice_settings ADD COLUMN focus TEXT NOT NULL DEFAULT ''")
            if "hybrid_retrieval" not in columns:
                connection.execute("ALTER TABLE practice_settings ADD COLUMN hybrid_retrieval INTEGER NOT NULL DEFAULT 0")
            if "exercise_type" not in columns:
                connection.execute("ALTER TABLE practice_settings ADD COLUMN exercise_type TEXT NOT NULL DEFAULT 'standard'")
            if "code_topic" not in columns:
                connection.execute("ALTER TABLE practice_settings ADD COLUMN code_topic TEXT NOT NULL DEFAULT 'random'")
            if "daily_minutes" not in columns:
                connection.execute(
                    f"ALTER TABLE practice_settings ADD COLUMN daily_minutes INTEGER NOT NULL DEFAULT {DEFAULT_DAILY_MINUTES}"
                )

    def load(self) -> PracticeSettings:
        with closing(sqlite3.connect(self.database)) as connection:
            row = connection.execute("""
                SELECT goal, min_minutes, max_minutes, enabled, focus, hybrid_retrieval, exercise_type, code_topic,
                       daily_minutes
                FROM practice_settings WHERE id = 1
            """).fetchone()
        if row is None:
            return PracticeSettings()
        goal, minimum, maximum, enabled, focus, hybrid, exercise_type, code_topic, daily_minutes = row
        return PracticeSettings(goal, minimum, maximum, bool(enabled), focus, bool(hybrid),
                                normalize_skill_id(exercise_type), code_topic, daily_minutes)

    def save(self, settings: PracticeSettings) -> None:
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("""
                INSERT INTO practice_settings (
                    id, goal, min_minutes, max_minutes, enabled, focus, hybrid_retrieval, exercise_type, code_topic,
                    daily_minutes
                )
                VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET goal = excluded.goal,
                    min_minutes = excluded.min_minutes, max_minutes = excluded.max_minutes,
                    enabled = excluded.enabled, focus = excluded.focus,
                    hybrid_retrieval = excluded.hybrid_retrieval, exercise_type = excluded.exercise_type,
                    code_topic = excluded.code_topic, daily_minutes = excluded.daily_minutes
            """, (
                settings.goal, settings.min_minutes, settings.max_minutes, settings.enabled,
                settings.focus, settings.hybrid_retrieval, settings.exercise_type, settings.code_topic,
                settings.daily_minutes,
            ))
