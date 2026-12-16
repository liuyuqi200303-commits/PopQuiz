"""练习会话、补题请求与内存题队列。"""

from __future__ import annotations

from collections import deque
from enum import Enum, auto

from backend.app.domain.models import Question
from backend.app.domain.question_bank import QUESTIONS

from .generation_worker import GenerationOutcome


REFILL_AT = 2


class RoundPhase(Enum):
    IDLE = auto()
    GENERATING = auto()
    READY = auto()
    FAILED = auto()
    FINISHED = auto()
    PAUSED = auto()


class PracticeRound:
    def __init__(self) -> None:
        self.goal = ""
        self.request_id = 0
        self.generation_pending = False
        self.paused = False
        self.error = ""
        self.retryable = False
        self.total = 0
        self._questions: deque[Question] = deque()

    @property
    def phase(self) -> RoundPhase:
        if self.paused:
            return RoundPhase.PAUSED
        if self._questions:
            return RoundPhase.READY
        if self.generation_pending:
            return RoundPhase.GENERATING
        if self.error:
            return RoundPhase.FAILED
        if self.total and not self.goal:
            return RoundPhase.FINISHED
        return RoundPhase.IDLE

    @property
    def remaining(self) -> int:
        return len(self._questions)

    @property
    def source(self) -> str:
        return "AI 出题" if self.goal else "内置题库"

    @property
    def next_question(self) -> Question | None:
        return self._questions[0] if self._questions else None

    @property
    def can_pause(self) -> bool:
        return bool(self.goal or self._questions)

    def start_generation(self, goal: str) -> int | None:
        if goal != self.goal:
            self._reset(goal)
        self.paused = False
        return self.request_refill()

    def _reset(self, goal: str) -> None:
        self.goal = goal
        self.generation_pending = False
        self.paused = False
        self.error = ""
        self.retryable = False
        self.total = 0
        self._questions.clear()

    def request_refill(self, *, retry: bool = False) -> int | None:
        """同一会话仅允许一个补题请求。失败后等待用户操作。"""
        if self.paused or not self.goal or self.generation_pending or self.remaining > REFILL_AT:
            return None
        if self.error and not (retry and self.retryable):
            return None
        self.request_id += 1
        self.generation_pending = True
        self.error = ""
        self.retryable = False
        return self.request_id

    def receive_generation(self, outcome: GenerationOutcome) -> bool:
        if not self.generation_pending or outcome.request_id != self.request_id:
            return False
        self.generation_pending = False
        if outcome.questions:
            self._questions.extend(outcome.questions)
            self.total += len(outcome.questions)
        else:
            self.error = outcome.error or "模型没有返回题目，请重试。"
            self.retryable = outcome.retryable
        return True

    def use_builtin(self) -> None:
        self._reset("")
        self._questions.extend(QUESTIONS)
        self.total = len(QUESTIONS)

    def pause(self) -> None:
        if self.can_pause:
            self.paused = True

    def resume(self) -> int | None:
        self.paused = False
        return self.request_refill()

    def take_question(self) -> tuple[Question, int] | None:
        if self.phase is not RoundPhase.READY:
            return None
        order = self.total - self.remaining + 1
        return self._questions.popleft(), order
