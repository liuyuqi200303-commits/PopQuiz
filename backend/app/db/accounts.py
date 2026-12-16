"""本机账号和可撤销的浏览器会话。"""

from contextlib import closing
from dataclasses import dataclass
from hashlib import pbkdf2_hmac, sha256
from pathlib import Path
from secrets import compare_digest, token_bytes, token_urlsafe
import sqlite3
import time
from uuid import uuid4

SESSION_SECONDS = 30 * 24 * 60 * 60


@dataclass(frozen=True)
class Account:
    id: str
    username: str


def _password_hash(password: str, salt: bytes) -> bytes:
    return pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


class Accounts:
    def __init__(self, database: Path) -> None:
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    salt BLOB NOT NULL, password_hash BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_sessions (
                    token_hash BLOB PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
                    expires INTEGER NOT NULL
                );
            """)

    def register(self, username: str, password: str) -> Account | None:
        account = Account(uuid4().hex, username)
        salt = token_bytes(16)
        digest = _password_hash(password, salt)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            inserted = connection.execute("""
                INSERT INTO accounts VALUES (?, ?, ?, ?) ON CONFLICT(username) DO NOTHING
            """, (account.id, username, salt, digest)).rowcount
        return account if inserted else None

    def authenticate(self, username: str, password: str) -> Account | None:
        with closing(sqlite3.connect(self.database)) as connection:
            row = connection.execute("""
                SELECT id, username, salt, password_hash FROM accounts WHERE username = ?
            """, (username,)).fetchone()
        salt, expected = (row[2], row[3]) if row else (bytes(16), bytes(32))
        valid = compare_digest(_password_hash(password, salt), expected)
        return Account(row[0], row[1]) if row and valid else None

    def start_session(self, account: Account) -> str:
        token = token_urlsafe(32)
        now = int(time.time())
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("DELETE FROM account_sessions WHERE expires <= ?", (now,))
            connection.execute("INSERT INTO account_sessions VALUES (?, ?, ?)", (
                sha256(token.encode()).digest(), account.id, now + SESSION_SECONDS,
            ))
        return token

    def session_account(self, token: str) -> Account | None:
        if not token or len(token) != 43:
            return None
        with closing(sqlite3.connect(self.database)) as connection:
            row = connection.execute("""
                SELECT accounts.id, accounts.username FROM account_sessions
                JOIN accounts ON accounts.id = account_sessions.account_id
                WHERE token_hash = ? AND expires > ?
            """, (sha256(token.encode()).digest(), int(time.time()))).fetchone()
        return Account(*row) if row else None

    def end_session(self, token: str) -> None:
        if token:
            with closing(sqlite3.connect(self.database)) as connection, connection:
                connection.execute("DELETE FROM account_sessions WHERE token_hash = ?", (sha256(token.encode()).digest(),))
