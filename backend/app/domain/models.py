"""PopQuiz 跨应用边界使用的练习数据。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

GENERATED_QUESTION_COUNT = 5
MAX_GOAL_LENGTH = 160
QUESTION_TITLE_LENGTH = 36
QUESTION_TAG_LENGTH = 16
QUESTION_PROMPT_LENGTH = 900
QUESTION_RUBRIC_LIMIT = 4
DIFFICULTIES = ("基础", "中等", "进阶")


@dataclass(frozen=True)
class Question:
    """一道练习题。"""

    title: str
    prompt: str
    reference: str
    tags: tuple[str, ...] = ()
    difficulty: str = ""
    assessment_mode: Literal["objective", "open"] = "open"
    rubric: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    code_id: str | None = None
    kind: Literal["question", "card"] = "question"
    card_type: Literal["vocabulary"] | None = None
    source_evidence: tuple[tuple[str, str], ...] = ()
    reference_extension: str = ""


class PracticeError(Exception):
    """练习请求失败。retryable 表示重试是否有机会恢复。"""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class ReviewResult:
    """一次点评的结构化结果。"""

    correct_points: tuple[str, ...] = ()
    supplement_points: tuple[str, ...] = ()
    raw: str = ""
    degraded: bool = False  # 模型没按 JSON 输出，退化成了纯文本
    weak_topics: tuple[str, ...] = ()
    verified_reference: str = ""
    confirmation_reason: str = ""
    example_answer: str = ""
    extension_points: tuple[str, ...] = ()
    feedback_separated: bool = False
    code_verdict: str = ""
    objective_verdict: Literal["correct", "incorrect", "unrecognized"] | None = None
