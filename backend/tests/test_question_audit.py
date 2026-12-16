"""离线验证单题审核的模型输入隔离和三个裁决结果。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.db.settings import SettingsStore
from backend.app.domain.models import PracticeError, Question
from backend.app.integrations.bailian import BailianReviewer
from backend.app.main import create_app
from backend.app.services.scheduler import PracticeScheduler
from backend.app.workflows.question_audit import build_question_audit


def test_question_audit_roles_and_verdicts() -> None:
    scenarios = (
        ("什么是幂等写入？", "每次重试都加一。", "重复请求的效果保持一致。", "revise", "参考答案要求重复写入。"),
        ("最好的数据库是哪个？", "SQLite", "要看并发量和部署要求。", "manual_review", "缺少负载和部署条件。"),
        ("计算 18 + 27。", "先凑到 20，结果为 45。", "相加个位和十位，结果为 45。", "pass", "两种算法均得出 45。"),
    )
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        model = BailianReviewer(api_key="fake-key")
        scheduler = PracticeScheduler(SettingsStore(folder / "settings.db"), lambda _: ())
        app = create_app(model, scheduler=scheduler, web_root=folder, request_exit=lambda: None)
        url = "/v1/settings/question-audit"
        with TestClient(app, base_url="http://127.0.0.1:8765") as client:
            assert client.post(url, json={"goal": "测试"}).status_code == 403
            client.get("/v1/settings").raise_for_status()
            for prompt, reference, solution, verdict, reason in scenarios:
                calls = []

                def simulated_chat(messages, name, _schema, *, max_tokens):
                    calls.append((name, json.loads(messages[-1]["content"])))
                    if name == "question_batch":
                        return json.dumps({"questions": [
                            {"title": f"题目 {index}", "prompt": prompt if index == 0 else f"其他题 {index}",
                             "reference": reference, "tags": ["示例"], "difficulty": "基础"}
                            for index in range(5)
                        ]})
                    if name == "independent_answer":
                        return json.dumps({"answer": solution, "question_valid": True,
                                           "has_unique_answer": True, "reason": "模拟可判题"})
                    return json.dumps({"verdict": verdict, "reason": reason})

                with patch.object(model, "_chat_with_retry", side_effect=simulated_chat):
                    response = client.post(url, json={"goal": "测试"})
                response.raise_for_status()
                result = response.json()
                assert result["decision"] == {"verdict": verdict, "reason": reason, "accepted_answer": "neither"}
                assert result["independent_answer"] == solution
                assert calls == [
                    ("question_batch", {"学习目标": "测试"}),
                    ("independent_answer", {"题干": prompt}),
                    ("question_audit", {"题干": prompt, "参考答案": reference, "独立答案": solution}),
                ]
                assert scheduler.status().queued == 0


def test_question_audit_stops_on_solver_failure() -> None:
    def fail(_prompt):
        raise PracticeError("解题请求失败")

    def judge(*_args):
        raise AssertionError("解题失败后不能调用裁决")

    graph = build_question_audit(lambda _goal: (Question("标题", "题干", "参考"),), fail, judge)
    try:
        graph.invoke({"goal": "测试"})
    except PracticeError as exc:
        assert str(exc) == "解题请求失败"
    else:
        raise AssertionError("应回传解题失败")
