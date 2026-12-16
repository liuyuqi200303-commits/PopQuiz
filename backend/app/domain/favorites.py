"""题目收藏的本机数据。"""

from dataclasses import dataclass, replace

from .history import PracticeAttempt
from .models import Question

DEFAULT_FOLDER_ID = "default"
DEFAULT_FOLDER_NAME = "默认收藏夹"


@dataclass(frozen=True)
class FavoriteQuestion:
    attempt_id: str
    goal: str
    focus: str
    question: Question

    @classmethod
    def from_attempt(cls, attempt: PracticeAttempt) -> "FavoriteQuestion":
        question = attempt.question
        if attempt.review and attempt.review.verified_reference:
            question = replace(question, reference=attempt.review.verified_reference)
        return cls(attempt.id, attempt.goal, attempt.focus, question)


@dataclass(frozen=True)
class FavoriteCollection:
    folder: str
    items: tuple[FavoriteQuestion, ...]
