"""保存当前生成的知识卡组。"""

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from pydantic import TypeAdapter

from backend.app.domain.models import Question


@dataclass(frozen=True)
class FlashcardDeck:
    label: str
    cards: tuple[Question, ...]


_DECK = TypeAdapter(FlashcardDeck)


class FlashcardStore:
    def __init__(self, database: Path) -> None:
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS flashcard_deck (
                    id INTEGER PRIMARY KEY CHECK (id = 1), body TEXT NOT NULL
                )
            """)

    def load(self) -> FlashcardDeck | None:
        with closing(sqlite3.connect(self.database)) as connection:
            row = connection.execute("SELECT body FROM flashcard_deck WHERE id = 1").fetchone()
        return _DECK.validate_json(row[0]) if row else None

    def save(self, deck: FlashcardDeck) -> None:
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("""
                INSERT INTO flashcard_deck VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET body = excluded.body
            """, (_DECK.dump_json(deck).decode("utf-8"),))
