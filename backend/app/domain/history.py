"""本机学习记录。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Literal

from .models import Question, ReviewResult

AttemptState = Literal["pending", "reviewed", "failed", "skipped"]
LearningTools = dict[str, Callable[[], dict]]


@dataclass(frozen=True)
class PracticeAttempt:
    id: str
    goal: str
    focus: str
    question: Question
    answer: str
    created_at: datetime
    state: AttemptState
    review: ReviewResult | None = None


@dataclass(frozen=True)
class HistoryPage:
    items: tuple[PracticeAttempt, ...]
    has_more: bool
