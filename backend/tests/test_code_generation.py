"""离线验证代码题的独立解和用例门槛。"""

import json
from dataclasses import replace
from unittest.mock import patch

from backend.app.domain.code_bank import CODE_QUESTIONS
from backend.app.domain.settings import PracticeSettings
from backend.app.integrations.bailian import BailianReviewer
from backend.app.integrations.python_sandbox import SandboxResult
from backend.app.services.practice import PracticeService


def test_checked_ai_code_questions_and_builtin_fallback() -> None:
    candidate = {
        "title": "计算复习时长", "prompt": "返回列表的总分钟数，空列表返回零。",
        "signature": "def total(values):",
        "reference_code": "def total(values):\n    return sum(values)",
        "cases_json": json.dumps([{"args": [values], "expected": sum(values)} for values in ([5], [], [1, 2], [0])]),
    }
    model = BailianReviewer(api_key="offline")
    practice = PracticeService(model)
    settings = PracticeSettings(
        goal="根据语文笔记出题", focus="文言虚词", exercise_type="python_ai", code_topic="lists",
    )
    assert PracticeSettings(exercise_type="python_ai").has_direction
    list_fallback = tuple(question for question in CODE_QUESTIONS if "遍历" in question.tags)
    bad_solver = False
    weak_tests = False

    def response(messages, name, _schema, *, max_tokens):
        data = json.loads(messages[-1]["content"])
        if name == "code_question":
            assert "列表与遍历" in data["学习目标"]
            assert "语文笔记" not in data["学习目标"] and "文言虚词" not in data["学习目标"]
            return json.dumps(candidate)
        assert name == "independent_code"
        assert data == {"标题": candidate["title"], "题干": candidate["prompt"], "签名": candidate["signature"]}
        code = "def total(values):\n    return -999" if bad_solver else "def total(values):\n    return sum(iter(values))"
        return json.dumps({"code": code})

    def run(name, source, args, cancel):
        assert name == "total" and not cancel.is_set()
        (values,) = args
        if "-999" in source:
            return SandboxResult("returned", -999)
        if "return 5" in source and not weak_tests:
            return SandboxResult("returned", 5)
        return SandboxResult("returned", sum(values))

    with patch.object(model, "_chat_with_retry", side_effect=response), patch(
        "backend.app.integrations.python_sandbox.PythonSandbox.run", side_effect=run,
    ) as sandbox:
        question, *rest = practice.generate_for_settings(settings)
        assert question.code_id.startswith("ai-") and tuple(rest) == list_fallback
        assert sandbox.call_count == 12
        exercise = practice.code_exercise(question.code_id)
        assert len(exercise.examples) == 1 and len(exercise.hidden) == 3
        bad_solver = True
        assert practice.generate_for_settings(settings) == list_fallback
        bad_solver = False
        weak_tests = True
        assert practice.generate_for_settings(settings) == list_fallback
        with patch("backend.app.services.practice.choice", return_value="lists"):
            assert set(practice.generate_for_settings(replace(settings, code_topic="random"))) == set(CODE_QUESTIONS)
