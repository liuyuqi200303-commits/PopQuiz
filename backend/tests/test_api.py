"""FastAPI 路由与本地 HTTP 集成测试，无需百炼 Key。"""

import json
import threading

import httpx
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.domain.audit import IndependentSolution
from desktop.local_server import local_api
from backend.app.domain.models import PracticeError, ReviewResult
from backend.app.domain.history import LearningTools, PracticeTarget
from backend.app.domain.notes import EvidenceIssues, SourceMaterial


class FakeModel:
    def __init__(self) -> None:
        self.goals: list[str] = []
        self.targets: list[list[PracticeTarget]] = []
        self.review_topics: list[tuple[str, ...]] = []
        self.reviews: list[tuple[str, str, str]] = []
        self.recommended: list[str] = []
        self.solved: list[str] = []
        self.evidence_checks: list[dict[int, dict]] = []

    def describe(self) -> str:
        return "FakeModel（离线）"

    def draft_code_question(self, _goal: str) -> str:
        raise PracticeError("离线模型未配置代码题生成。", retryable=False)

    def verify_sourced_answers(self, questions: dict[int, dict]) -> EvidenceIssues:
        self.evidence_checks.append(questions)
        return {}

    def repair_sourced_answers(
        self, questions: dict[int, dict], issues: EvidenceIssues, citations: dict[str, SourceMaterial],
    ) -> dict[int, dict]:
        raise AssertionError("模拟的正常题无需修复")

    def suggest_direction_candidates(self, goal: str) -> str:
        self.recommended.append(goal)
        directions = ["词汇辨析", "英文短文阅读", "练习用例子支持观点"]
        return json.dumps({"directions": ["重复"] * 3 if goal == "无效推荐" else directions})

    def generate_candidate_batch(
        self, goal: str, *, learning_tools: LearningTools | None = None,
        targets: list[PracticeTarget] | None = None,
    ) -> str:
        self.targets.append(targets or [])
        review_topics = learning_tools["get_weak_topics"]()["需要复习的技能"] if learning_tools else ()
        self.goals.append(goal)
        self.review_topics.append(review_topics)
        if goal == "模型不可用":
            raise PracticeError("模型无法访问", retryable=False)
        if goal == "无效结果":
            return "{}"
        questions = [
            {
                "title": f"练习 {index}", "prompt": f"{goal} 的练习题 {index}",
                "reference": f"参考答案 {index}", "tags": ["模拟"], "difficulty": "基础",
                "assessment_mode": "objective", "rubric": [],
            }
            for index in range(1, 6)
        ]
        for question, topic in zip(questions, review_topics):
            question["prompt"] += f"，本题复习 {topic}"
            question["tags"] = [topic]
        return json.dumps({"questions": questions})

    def review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult:
        self.reviews.append((question_prompt, reference, answer))
        return ReviewResult(
            correct_points=("回答已收到",),
            supplement_points=("可以加一个例子",),
            weak_topics=("观点举例",),
            extension_points=("尝试另一种表达",),
            feedback_separated=True,
        )

    def solve_for_audit(self, prompt: str) -> IndependentSolution:
        self.solved.append(prompt)
        return IndependentSolution("参考答案 1", True, True, "离线测试")

    def judge_question(self, *_args):
        raise AssertionError("答案一致时不应运行裁决")


def test_fastapi_routes() -> None:
    model = FakeModel()
    with TestClient(create_app(model, api_token="offline-token")) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert "/v1/reviews" in client.get("/openapi.json").json()["paths"]
        path = "/v1/questions/generate"
        assert client.post(path, json={"goal": "雅思"}).status_code == 401
        assert model.goals == []

        headers = {"Authorization": "Bearer offline-token"}
        assert client.post(path, headers=headers, json={"goal": " "}).status_code == 422
        assert client.post(path, headers=headers, json={"goal": "长" * 161}).status_code == 422
        assert model.goals == []
        generated = client.post(path, headers=headers, json={"goal": "  雅思  "})
        assert generated.status_code == 200
        assert len(generated.json()["questions"]) == 5 and model.goals == ["雅思"]
        invalid = client.post(path, headers=headers, json={"goal": "无效结果"})
        assert invalid.status_code == 503 and invalid.json()["retryable"] is True
        error = client.post(path, headers=headers, json={"goal": "模型不可用"})
        assert error.status_code == 502
        assert error.json() == {"message": "模型无法访问", "retryable": False}


def test_local_api_lifecycle() -> None:
    model = FakeModel()
    with local_api(model) as backend:
        server_thread, = (thread for thread in threading.enumerate() if thread.name == "popquiz-api")
        assert backend.base_url.startswith("http://127.0.0.1:")
        assert backend.describe() == model.describe()
        questions = backend.generate_questions("LangGraph")
        question = questions[0]
        assert len(questions) == 5 and question.tags == ("模拟",)
        result = backend.review(question.prompt, question.reference, "我的作答")
        assert result.correct_points == ("回答已收到",)
        assert model.reviews == [(question.prompt, question.reference, "我的作答")]
        try:
            backend.generate_questions("模型不可用")
        except PracticeError as exc:
            assert str(exc) == "模型无法访问" and not exc.retryable
        else:
            raise AssertionError("API 客户端应保留不可重试错误")
    assert not server_thread.is_alive()
    try:
        httpx.get(f"{backend.base_url}/health", timeout=1, trust_env=False)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return
    raise AssertionError("桌面退出后，本地 API 仍在监听")
