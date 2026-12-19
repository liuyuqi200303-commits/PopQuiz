"""通过真实工作流检查运行记录，使用替身隔离模型调用。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from langchain_core.messages import AIMessage

from backend.app.db.history import HistoryStore
from backend.app.domain.audit import AuditDecision, IndependentSolution
from backend.app.domain.models import PracticeError
from backend.app.domain.settings import PracticeSettings
from backend.app.integrations.bailian import BailianReviewer
from backend.app.services.practice import PracticeService
from backend.app.services.run_log import RunLog, step
from .test_api import FakeModel


def test_agent_run_log() -> None:
    model = FakeModel()
    prompt = "单选题：哪项是四十五？ A. 44 B. 45 C. 46"
    model.solve_for_audit = Mock(return_value=IndependentSolution("45", True, True, "私有依据"))
    model.judge_question = Mock(return_value=AuditDecision("pass", "私有原因", "reference"))
    with TemporaryDirectory() as folder:
        practice = PracticeService(model, HistoryStore(Path(folder) / "history.db"))
        practice.generate_for_settings(PracticeSettings(goal="私有目标", focus="计算"))
        generated, = practice.runs.recent()
        assert generated["role"] == "generation" and generated["steps"][0]["role"] == "author"
        assert [step["name"] for step in generated["steps"]] == [
            "生成候选题", "get_weak_topics", "校验候选题",
        ]
        result = practice.review_with_verified_reference(prompt, "45", "44", tags=("加法",))
        assert result.objective_verdict == "incorrect"
        assert result.weak_topics == ("加法",)
        same = practice.runs.recent()[0]
        assert same["role"] == "verification" and same["steps"][1]["outcome"] == "agree"
        assert [step["name"] for step in same["steps"]] == ["独立解题", "比较答案", "程序判分"]
        model.solve_for_audit.return_value = IndependentSolution("46", True, True, "私有依据")
        practice.review_with_verified_reference(prompt, "45", "私有答案")
        conflict = practice.runs.recent()[0]
        assert [step["name"] for step in conflict["steps"]] == ["独立解题", "比较答案", "裁决", "程序判分"]
        assert conflict["steps"][2]["detail"] == "采用参考答案"
        assert conflict["steps"][1]["outcome"] == "conflict"
        assert conflict["steps"][2]["outcome"] == "resolved"
        model.judge_question.return_value = AuditDecision("manual_review", "私有原因", "neither")
        practice.review_with_verified_reference(prompt, "45", "44")
        judge = practice.runs.recent()[0]["steps"][-1]
        assert judge["role"] == "judge" and judge["outcome"] == "unresolved"
        model.solve_for_audit.side_effect = PracticeError("私有异常")
        try:
            practice.review_with_verified_reference(prompt, "45", "私有答案")
        except PracticeError:
            pass
        records = practice.runs.recent()
        assert records[0]["role"] == "verification"
        assert records[0]["routes"][0]["route"] == "verify"
        assert records[0]["status"] == records[0]["steps"][0]["status"] == "failed"
        assert "私有" not in json.dumps(records, ensure_ascii=False, default=str)
        assert all(run["duration_ms"] >= 0 for run in records)
        for _ in range(101):
            practice.suggest_directions("私有目标")
        assert len(practice.runs.recent()) == 100


def test_model_usage() -> None:
    """嵌套步骤按直接调用归属。截断重试保留已有用量，缺失数据不做估算。"""
    model = BailianReviewer(api_key="offline", _sleep=lambda _: None)
    model.__dict__["_chat_model"] = Mock()
    model._chat_model.invoke.side_effect = [
        AIMessage(content="...", response_metadata={"finish_reason": "length"},
                  usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}),
        AIMessage(content="ok", response_metadata={"token_usage": {"prompt_tokens": 11, "completion_tokens": 3}}),
        AIMessage(content="ok"),
    ]
    log = RunLog()
    with log.task("生成"):
        with step("外层"):
            with step("内层"):
                model.suggest_direction_candidates("私有目标")
            model.suggest_direction_candidates("私有目标")
    run, = log.recent()
    outer, inner = run["steps"]
    assert inner["usage"] == {"calls": 2, "missing": 0, "input_tokens": 21, "output_tokens": 5}
    assert outer["usage"]["calls"] == outer["usage"]["missing"] == 1
    assert run["usage"] == {"calls": 3, "missing": 1, "input_tokens": 21, "output_tokens": 5}
    assert "私有目标" not in json.dumps(run, ensure_ascii=False, default=str)
