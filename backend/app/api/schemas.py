"""FastAPI 请求与响应结构。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.app.domain.models import MAX_GOAL_LENGTH, Question

NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
LearningGoal = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_GOAL_LENGTH)
]


class GenerateQuestionsRequest(BaseModel):
    goal: LearningGoal


class GenerateQuestionsResponse(BaseModel):
    questions: tuple[Question, ...]


class ReviewRequest(BaseModel):
    question: NonEmptyText
    reference: NonEmptyText
    answer: NonEmptyText
    verify_reference: bool = False
    assessment_mode: Literal["objective", "open"] = "objective"
    tags: tuple[NonEmptyText, ...] = Field(default=(), max_length=3)
    rubric: tuple[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)], ...] = Field(
        default=(), max_length=4,
    )


class ApiError(BaseModel):
    message: str
    retryable: bool


class PublicCodeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["passed", "wrong", "runtime", "output", "timeout", "limit"]
    inputs: str = Field(max_length=2000)
    expected: str = Field(max_length=2000)
    actual: str | None = Field(default=None, max_length=2000)


class CodeFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1500)
    code: str = Field(min_length=1, max_length=32768)
    verdict: Literal["passed", "wrong", "runtime", "output", "timeout", "limit"]
    passed: int = Field(ge=0, le=4)
    total: int = Field(ge=1, le=4)
    public_examples: list[PublicCodeResult] = Field(max_length=4)
