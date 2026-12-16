"""桌面工作线程使用的本地 PopQuiz API 客户端。"""

import httpx
from pydantic import TypeAdapter, ValidationError
from backend.app.api.schemas import CodeFeedbackRequest

from backend.app.domain.choices import parse_choice_question
from backend.app.domain.fill_blanks import split_fill_blanks
from backend.app.domain.models import PracticeError, Question, ReviewResult

_QUESTIONS = TypeAdapter(tuple[Question, ...])
_REVIEW = TypeAdapter(ReviewResult)


class PracticeApiClient:
    def __init__(self, base_url: str, token: str, model_label: str, timeout: float) -> None:
        self.base_url = base_url
        self._token = token
        self._model_label = model_label
        self._timeout = timeout

    def describe(self) -> str:
        return self._model_label

    def generate_questions(self, goal: str) -> tuple[Question, ...]:
        body = self._post("/v1/questions/generate", {"goal": goal})
        try:
            return _QUESTIONS.validate_python(body.get("questions"))
        except ValidationError as exc:
            raise PracticeError("本地服务返回了无效的题目数据。") from exc

    def review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult:
        return self._review(question_prompt, reference, answer, verify=False)

    def review_for_practice(self, question: Question, answer: str) -> ReviewResult:
        prompt = question.prompt
        if question.assessment_mode == "objective":
            choice = parse_choice_question(prompt, title=question.title)
            if choice and choice != parse_choice_question(prompt):
                instruction = "多选题" if choice.multiple else "单选题"
                prompt = f"{instruction}：{prompt}"
            elif not choice and split_fill_blanks(prompt, title=question.title) and not split_fill_blanks(prompt):
                prompt = f"填空题：{prompt}"
        return self._review(
            prompt, question.reference, answer, verify=question.assessment_mode == "objective",
            assessment_mode=question.assessment_mode, rubric=question.rubric, tags=question.tags,
        )

    def _review(
        self, question_prompt: str, reference: str, answer: str, *,
        verify: bool, assessment_mode: str = "objective", rubric: tuple[str, ...] = (), tags: tuple[str, ...] = (),
    ) -> ReviewResult:
        body = self._post(
            "/v1/reviews",
            {"question": question_prompt, "reference": reference, "answer": answer, "verify_reference": verify,
             "assessment_mode": assessment_mode, "rubric": rubric, "tags": tags},
            timeout=self._timeout * 3 if verify else self._timeout,
        )
        try:
            return _REVIEW.validate_python(body)
        except ValidationError as exc:
            raise PracticeError("本地服务返回了无效的点评数据。") from exc

    def review_code(self, request: CodeFeedbackRequest) -> ReviewResult:
        body = self._post("/v1/code/review", request.model_dump(exclude_none=True))
        try:
            return _REVIEW.validate_python(body)
        except ValidationError as exc:
            raise PracticeError("本地服务返回了无效的代码点评。") from exc

    def _post(self, path: str, payload: dict, *, timeout: float | None = None) -> dict:
        try:
            with httpx.Client(base_url=self.base_url, timeout=timeout or self._timeout, trust_env=False) as client:
                response = client.post(
                    path, json=payload, headers={"Authorization": f"Bearer {self._token}"},
                )
        except httpx.RequestError as exc:
            raise PracticeError("本地 PopQuiz 服务无法连接或响应超时。") from exc

        try:
            body = response.json()
        except ValueError:
            body = None
        if response.is_success and isinstance(body, dict):
            return body
        if isinstance(body, dict):
            message, retryable = body.get("message"), body.get("retryable")
            if isinstance(message, str) and isinstance(retryable, bool):
                raise PracticeError(message, retryable=retryable)
            if isinstance(body.get("detail"), str):
                raise PracticeError(body["detail"], retryable=False)
        raise PracticeError(
            f"本地 PopQuiz 服务返回异常（HTTP {response.status_code}）。",
            retryable=response.is_success or response.status_code >= 500,
        )
