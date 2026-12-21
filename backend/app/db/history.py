"""SQLite 学习记录读写。每个操作使用自己的连接。"""

from __future__ import annotations

from contextlib import closing
from collections.abc import Iterator
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from pydantic import TypeAdapter

from backend.app.domain.history import HistoryPage, PracticeAttempt, TopicEvidence
from backend.app.domain.models import Question, ReviewResult

_QUESTION = TypeAdapter(Question)
_REVIEW = TypeAdapter(ReviewResult)


def _iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


class HistoryStore:
    def __init__(self, database: Path) -> None:
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS practice_attempts (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    focus TEXT NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    state TEXT NOT NULL CHECK (state IN ('pending', 'reviewed', 'failed', 'skipped')),
                    review TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS attempts_by_time
                ON practice_attempts (created_at DESC, id DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS reviewed_attempts_by_direction
                ON practice_attempts (goal, focus, created_at DESC)
                WHERE state = 'reviewed'
            """)

    def add(self, attempt: PracticeAttempt) -> None:
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute("""
                INSERT INTO practice_attempts
                    (id, goal, focus, question, answer, created_at, state, review)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO NOTHING
            """, (
                attempt.id, attempt.goal, attempt.focus, json.dumps(asdict(attempt.question), ensure_ascii=False),
                attempt.answer, _iso_utc(attempt.created_at), attempt.state,
                json.dumps(asdict(attempt.review), ensure_ascii=False) if attempt.review is not None else None,
            ))

    def complete_review(self, attempt_id: str, result: ReviewResult | None) -> None:
        # UPDATE 保留用户的删除结果，迟到的点评不会重新插入记录。
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute("""
                UPDATE practice_attempts SET state = ?, review = ?
                WHERE id = ? AND state IN ('pending', 'failed')
            """, (
                "reviewed" if result is not None else "failed",
                json.dumps(asdict(result), ensure_ascii=False) if result is not None else None,
                attempt_id,
            ))

    def save_code_feedback(self, attempt_id: str, feedback: ReviewResult) -> None:
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute("""
                UPDATE practice_attempts SET review = json_set(
                    review, '$.correct_points', json(?), '$.supplement_points', json(?)
                )
                WHERE id = ? AND state = 'reviewed' AND json_extract(review, '$.code_verdict') <> ''
            """, (json.dumps(feedback.correct_points), json.dumps(feedback.supplement_points), attempt_id))

    def list(
        self, *, goal: str = "", from_at: datetime | None = None,
        before_at: datetime | None = None, limit: int = 25, offset: int = 0,
    ) -> HistoryPage:
        filters: list[str] = []
        values: list[str | int] = []
        if goal:
            filters.append("(instr(lower(goal), lower(?)) > 0 OR instr(lower(focus), lower(?)) > 0)")
            values.extend((goal, goal))
        if from_at is not None:
            filters.append("created_at >= ?")
            values.append(_iso_utc(from_at))
        if before_at is not None:
            filters.append("created_at < ?")
            values.append(_iso_utc(before_at))
        where = " WHERE " + " AND ".join(filters) if filters else ""
        sql = f"SELECT * FROM practice_attempts{where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        with closing(sqlite3.connect(self.database)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(sql, (*values, limit + 1, offset)).fetchall()
        return HistoryPage(tuple(self._read(row) for row in rows[:limit]), len(rows) > limit)

    @staticmethod
    def _read(row: sqlite3.Row) -> PracticeAttempt:
        return PracticeAttempt(
            id=row["id"], goal=row["goal"], focus=row["focus"],
            question=_QUESTION.validate_json(row["question"]), answer=row["answer"],
            created_at=datetime.fromisoformat(row["created_at"]), state=row["state"],
            review=_REVIEW.validate_json(row["review"]) if row["review"] else None,
        )

    def delete(self, attempt_id: str) -> bool:
        with closing(sqlite3.connect(self.database)) as conn, conn:
            return conn.execute("DELETE FROM practice_attempts WHERE id = ?", (attempt_id,)).rowcount > 0

    def submitted_topics(self, goal: str, focus: str, start: datetime, end: datetime) -> list[tuple[str, ...]]:
        """按提交统计计划进度，点评是否成功不影响已完成的练习量。"""
        sql = """
            SELECT json_extract(question, '$.tags') FROM practice_attempts
            WHERE goal = ? AND focus = ? AND created_at >= ? AND created_at < ?
              AND state <> 'skipped' AND coalesce(json_extract(question, '$.kind'), 'question') = 'question'
              AND json_extract(question, '$.code_id') IS NULL
            ORDER BY created_at, id
        """
        with closing(sqlite3.connect(self.database)) as conn:
            rows = conn.execute(sql, (goal, focus, _iso_utc(start), _iso_utc(end)))
            return [tuple(json.loads(tags or "[]")) for tags, in rows]

    def topic_evidence(self, goal: str, focus: str) -> Iterator[TopicEvidence]:
        """按时间倒序读取统计字段，不加载题干、代码、作答或点评正文。"""
        sql = """
            SELECT goal, focus, json_extract(question, '$.tags'), created_at,
                   json_extract(review, '$.objective_verdict'), json_extract(review, '$.code_verdict')
            FROM practice_attempts
            WHERE state = 'reviewed' AND review IS NOT NULL
              AND (? = '' OR goal = ?) AND (? = '' OR focus = ?)
              AND coalesce(json_extract(question, '$.kind'), 'question') <> 'card'
              AND NOT coalesce(json_extract(review, '$.degraded'), 0)
              AND coalesce(json_extract(review, '$.confirmation_reason'), '') = ''
            ORDER BY created_at DESC, id DESC
        """
        with closing(sqlite3.connect(self.database)) as conn:
            for target, direction, tags, stamp, verdict, code in conn.execute(sql, (goal, goal, focus, focus)):
                yield TopicEvidence(target, direction, tuple(json.loads(tags or "[]")),
                                    datetime.fromisoformat(stamp), verdict, code or "")

    def get(self, attempt_id: str) -> PracticeAttempt | None:
        with closing(sqlite3.connect(self.database)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)).fetchone()
        return self._read(row) if row is not None else None

    def pending_flashcard_reviews(self) -> tuple[PracticeAttempt, ...]:
        with closing(sqlite3.connect(self.database)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                WITH latest_recall AS (
                    SELECT *, row_number() OVER (
                        PARTITION BY json_extract(question, '$.prompt'), json_extract(question, '$.reference')
                        ORDER BY created_at DESC, id DESC
                    ) AS position
                    FROM practice_attempts
                    WHERE state = 'reviewed' AND goal = '知识卡'
                      AND answer IN ('记住了', '需复习') AND json_extract(question, '$.kind') = 'card'
                )
                SELECT * FROM latest_recall
                WHERE position = 1 AND answer = '需复习'
                ORDER BY created_at, id
            """).fetchall()
        return tuple(self._read(row) for row in rows)

    def recent_reviews(
        self, goal: str, focus: str, *, since: datetime, limit: int,
    ) -> tuple[ReviewResult, ...]:
        rows = self._recent_review_rows(goal, focus, since=since, limit=limit)
        return tuple(_REVIEW.validate_json(review) for _, review in rows)

    def recent_titled_reviews(
        self, goal: str, focus: str, *, since: datetime, limit: int,
    ) -> tuple[tuple[str, ReviewResult], ...]:
        rows = self._recent_review_rows(goal, focus, since=since, limit=limit)
        return tuple((title, _REVIEW.validate_json(review)) for title, review in rows)

    def _recent_review_rows(
        self, goal: str, focus: str, *, since: datetime, limit: int,
    ) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(self.database)) as conn:
            return conn.execute("""
                SELECT json_extract(question, '$.title'), review FROM practice_attempts
                WHERE goal = ? AND focus = ? AND created_at >= ? AND state = 'reviewed' AND review IS NOT NULL
                ORDER BY created_at DESC, id DESC LIMIT ?
            """, (goal, focus, _iso_utc(since), limit)).fetchall()
