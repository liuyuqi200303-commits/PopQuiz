"""在本地后端维护待练题、随机间隔与补题请求。"""

from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import math
import os
import random
import sqlite3
import threading
import time
from typing import Callable, Literal

from backend.app.db.history import HistoryStore
from backend.app.db.settings import SettingsStore
from backend.app.domain.code_bank import CODE_TOPICS
from backend.app.domain.models import PracticeError, Question
from backend.app.domain.settings import PracticeSettings
from backend.app.domain.skills import SKILLS, SkillSpec

REFILL_AT = 2
FLASHCARD_REVIEW_DELAY = timedelta(minutes=10)
SchedulePhase = Literal["paused", "needs_direction", "needs_confirmation", "preparing", "waiting", "answering", "error"]


def _configured_test_interval() -> int | None:
    """显式开启演示模式时使用 10 秒间隔。"""
    return 10 if os.environ.get("POPQUIZ_TEST_REMINDERS") == "1" else None


@dataclass(frozen=True)
class ScheduleStatus:
    settings: PracticeSettings
    phase: SchedulePhase
    queued: int
    seconds_until_due: int | None
    error: str
    answer_window_open: bool
    fixed_interval_seconds: int | None
    available_skills: tuple[SkillSpec, ...] = tuple(SKILLS.values())
    code_topics: tuple[tuple[str, str], ...] = tuple(CODE_TOPICS.items())


@dataclass(frozen=True)
class ScheduledQuestion:
    question: Question
    order: int
    settings: PracticeSettings
    is_review: bool = False


def _card_key(question: Question) -> tuple[str, str]:
    return question.prompt, question.reference


class PracticeScheduler:
    def __init__(
        self,
        store: SettingsStore,
        generate: Callable[[PracticeSettings], tuple[Question, ...]],
        *,
        clock: Callable[[], float] = time.monotonic,
        choose_seconds: Callable[[int, int], int] | None = None,
        history: HistoryStore | None = None,
        review_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._store = store
        self._generate = generate
        self._clock = clock
        self._history = history
        self._review_clock = review_clock
        self._recent_card_reviews: dict[tuple[str, str], datetime] = {}
        self._choose_seconds = choose_seconds or random.randint
        self._fixed_interval_seconds = _configured_test_interval() if choose_seconds is None else None
        self._settings = store.load()
        self._confirmed = False  # 已保存的设置用于回填，本次启动需重新确认。
        self._lock = threading.Lock()
        self._queue: deque[Question] = deque()
        self._revision = 0
        self._order = 0
        self._generating = False
        self._answering = False
        self._window_requested = False
        self._stopped = False
        self._paused = False
        self._error = ""
        self._due: float | None = None

    def save(self, settings: PracticeSettings) -> ScheduleStatus:
        with self._lock:
            self._store.save(settings)
            self._confirmed = True
            self._paused = False
            before = self._settings
            self._settings = settings
            if settings != replace(before, daily_minutes=settings.daily_minutes):
                self._due = None
            direction_changed = (
                (settings.goal, settings.focus, settings.exercise_type) != (before.goal, before.focus, before.exercise_type)
                or (settings.skill.presentation == "code" and settings.code_topic != before.code_topic)
            )
            if direction_changed or settings.hybrid_retrieval != before.hybrid_retrieval:
                self._revision += 1
                self._queue.clear()
            if direction_changed:
                self._order = 0
            self._error = ""
            self._arm()
            return self._status()

    def set_paused(self, paused: bool) -> bool:
        """托盘临时暂停调度，继续时从新间隔开始。首次启动仍需网页确认。"""
        with self._lock:
            if self._stopped or not self._confirmed or not self._settings.enabled:
                return False
            self._paused = paused
            if paused:
                self._due = None
            else:
                self._arm()
            return True

    def _can_schedule(self) -> bool:
        return (
            self._confirmed and self._settings.enabled and self._settings.has_direction
            and not self._stopped and not self._paused
        )

    def tick(self) -> None:
        with self._lock:
            if not self._can_schedule():
                return
            self._arm()
            if self._generating or self._error or len(self._queue) > REFILL_AT:
                return
            self._generating = True
            threading.Thread(
                target=self._generate_batch, args=(self._revision, self._settings),
                name="popquiz-refill", daemon=True,
            ).start()

    def refresh_questions(self, *, exercise_type: str | None = None) -> None:
        """资料库改变后让下一批题使用最新片段。"""
        with self._lock:
            if exercise_type is not None and self._settings.exercise_type != exercise_type:
                return
            self._revision += 1
            self._queue.clear()
            self._due = None
            self._error = ""

    def _generate_batch(self, revision: int, settings: PracticeSettings) -> None:
        questions: tuple[Question, ...] = ()
        error = ""
        try:
            questions = self._generate(settings)
            if not questions:
                error = "模型没有返回题目。请保存设置后重试。"
        except PracticeError as exc:
            error = str(exc)
        except Exception:
            error = "后台出题失败。请保存设置后重试。"
        with self._lock:
            self._generating = False
            if self._stopped or revision != self._revision:
                return
            self._queue.extend(questions)
            self._error = error
            self._arm()

    def _arm(self) -> None:
        if not self._can_schedule() or self._answering or not self._queue:
            return
        if self._due is None:
            lower = self._settings.min_minutes * 60
            upper = self._settings.max_minutes * 60
            delay = self._fixed_interval_seconds
            if delay is None:
                delay = self._choose_seconds(lower, upper)
            self._due = self._clock() + delay

    def take_due(self) -> ScheduledQuestion | None:
        with self._lock:
            if self._stopped or self._due is None or self._clock() < self._due:
                return None
            self._due = None
            if self._settings.exercise_type == "flashcard" and self._history is not None:
                question, is_review = self._take_card(self._history)
                if question is None:
                    self._arm()
                    return None
            else:
                question, is_review = self._queue.popleft(), False
            self._answering = True
            self._order += 1
            return ScheduledQuestion(question, self._order, self._settings, is_review)

    def _take_card(self, history: HistoryStore) -> tuple[Question | None, bool]:
        try:
            pending = history.pending_flashcard_reviews()
        except sqlite3.Error:
            return self._queue.popleft(), False

        now = self._review_clock()
        self._recent_card_reviews = {key: until for key, until in self._recent_card_reviews.items() if until > now}
        for attempt in pending:
            key = _card_key(attempt.question)
            if attempt.created_at + FLASHCARD_REVIEW_DELAY <= now and key not in self._recent_card_reviews:
                self._recent_card_reviews[key] = now + FLASHCARD_REVIEW_DELAY
                self._queue = deque(card for card in self._queue if _card_key(card) != key)
                return attempt.question, True

        waiting = {_card_key(attempt.question) for attempt in pending}
        for index, card in enumerate(self._queue):
            if _card_key(card) not in waiting:
                del self._queue[index]
                return card, False
        return None, False

    def finish_question(self) -> None:
        with self._lock:
            self._answering = False
            self._window_requested = False
            self._arm()

    def request_answer_window(self) -> bool:
        with self._lock:
            if self._stopped or not self._answering:
                return False
            self._window_requested = True
            return True

    def take_window_request(self) -> bool:
        with self._lock:
            pending = self._window_requested and not self._stopped
            self._window_requested = False
            return pending

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._due = None

    def status(self) -> ScheduleStatus:
        with self._lock:
            return self._status()

    def _status(self) -> ScheduleStatus:
        remaining = None if self._due is None else max(0, math.ceil(self._due - self._clock()))
        if self._paused or not self._settings.enabled:
            phase = "paused"
        elif not self._settings.has_direction:
            phase = "needs_direction"
        elif not self._confirmed:
            phase = "needs_confirmation"
        elif self._answering:
            phase = "answering"
        elif self._due is not None:
            phase = "waiting"
        elif self._error:
            phase = "error"
        else:
            phase = "preparing"
        return ScheduleStatus(
            self._settings, phase, len(self._queue), remaining, self._error,
            self._answering, self._fixed_interval_seconds,
        )
