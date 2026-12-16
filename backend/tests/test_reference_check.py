"""用日常点评接口离线验证条件裁决。"""

import json
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.app.domain.audit import AuditDecision
from backend.app.domain.objective_answers import compare_answers
from backend.app.integrations.bailian import BailianReviewer
from backend.app.main import create_app

from .test_api import FakeModel


def test_practice_review_routes_only_conflicts_to_arbitration() -> None:
    vocabulary = '请从下列选项中选出与单词 "abandon" 意思最接近的一项： A. 放弃 B. 获得 C. 坚持 D. 创造'
    assert compare_answers(vocabulary, "最终答案：A. 放弃\n说明", "放弃") == "agree"
    assert compare_answers(vocabulary, "A", "B. 获得") == "conflict"
    assert compare_answers(vocabulary, "A", "A. 获得") == "uncertain"
    assert compare_answers(vocabulary, "A. 获得", "A. 获得") == "uncertain"
    assert compare_answers(vocabulary, "A", "**最终答案：A**。解析：指放弃。") == "agree"
    assert compare_answers(vocabulary.replace("选出", "选择所有"), "A", "B") == "uncertain"
    bracketed = "请选出最接近 abandon 的词：（Ａ）放弃 （Ｂ）获得 （Ｃ）坚持 （Ｄ）创造"
    for variant in ("选 Ａ", "正确答案是 A 放弃", "（A）放弃", "放弃（Ａ）", "**放弃**"):
        assert compare_answers(bracketed, "A", variant) == "agree", variant
    assert compare_answers(bracketed, "A", "放弃（B）") == "uncertain"
    multiple = "多选：选出所有哺乳动物。 A. 猫 B. 麻雀 C. 鲸 D. 青蛙 E. 狗"
    assert compare_answers(multiple, "最终答案：A、C、E\n解释", "E, C and A") == "agree"
    assert compare_answers(multiple, "最终答案：ACE", "A, C") == "conflict"
    assert compare_answers(multiple, "ACE", "（E）、（C）、（A）") == "agree"
    assert compare_answers(multiple, "A、A、C", "AC") == "uncertain"
    assert compare_answers("单选：请选出全部正确答案。 A. 放弃 B. 获得", "A", "B") == "uncertain"
    assert compare_answers("单选：这是损坏的选项。 A. 放弃 C. 坚持", "A", "C") == "uncertain"
    assert compare_answers("Select the correct word: A) abandon B) acquire", "A", "The answer is abandon.") == "agree"
    assert compare_answers("求值：3×2", "最终答案：6.0\n过程略", "6") == "agree"
    assert compare_answers("判断：这里是测试。", "正确", "False") == "conflict"
    assert compare_answers("单选：选择一个单词", "A", "a") == "agree"
    assert compare_answers("请给出一个偶数", "2", "4") == "uncertain"
    assert compare_answers("改写成一个合法标识符", "foo", "FOO") == "uncertain"

    model = FakeModel()
    model.solve_for_audit = Mock()
    model.judge_question = Mock()
    with TestClient(create_app(model, api_token="offline-token")) as client:
        def submit(prompt, reference, solver_answer, decision=None, *, answer="用户作答", tags=()):
            model.solve_for_audit.reset_mock()
            model.solve_for_audit.return_value = solver_answer
            model.judge_question.reset_mock()
            model.judge_question.return_value = decision
            model.reviews.clear()
            response = client.post("/v1/reviews", headers={"Authorization": "Bearer offline-token"}, json={
                "question": prompt, "reference": reference, "answer": answer, "verify_reference": True, "tags": tags,
            }).raise_for_status().json()
            model.solve_for_audit.assert_called_once_with(prompt)
            return response

        prompt = "计算 18 + 27。"
        same = submit(prompt, "最终答案：45\n可以先凑整。", "45.0", answer="45.00")
        model.judge_question.assert_not_called()
        assert same["verified_reference"] == "最终答案：45\n可以先凑整。"
        assert same["objective_verdict"] == "correct" and not model.reviews

        choice = submit(vocabulary, "正确答案：A. 放弃", "放弃", answer="B", tags=("词义",))
        model.judge_question.assert_not_called()
        assert choice["verified_reference"] == "正确答案：A. 放弃"
        assert choice["objective_verdict"] == "incorrect" and choice["weak_topics"] == ["词义"]
        assert not model.reviews

        multiple_choice = submit(multiple, "最终答案：A, C, E", "E、A、C", answer="C, A, E")
        model.judge_question.assert_not_called()
        assert multiple_choice["verified_reference"] == "最终答案：A, C, E"
        assert multiple_choice["objective_verdict"] == "correct" and not model.reviews
        partial = submit(multiple, "ACE", "ACE", answer="A,C")
        assert partial["objective_verdict"] == "incorrect"
        malformed = submit(multiple, "ACE", "ACE", answer="A,A,C")
        assert malformed["objective_verdict"] == "unrecognized"
        judgment = submit("判断：水是液体。", "正确", "True", answer="错")
        assert judgment["objective_verdict"] == "incorrect" and not model.reviews

        conflict = submit(prompt, "44", "45", AuditDecision("revise", "参考答案加法有误", "independent"), answer="44")
        model.judge_question.assert_called_once_with(prompt, "44", "45")
        assert conflict["verified_reference"] == "45"
        assert conflict["objective_verdict"] == "incorrect" and not model.reviews

        unresolved = submit(prompt, "44", "45", AuditDecision("manual_review", "暂无法确认", "neither"))
        model.judge_question.assert_called_once_with(prompt, "44", "45")
        assert "暂不判断正误" in unresolved["confirmation_reason"] and not model.reviews

        alternate = submit("给出一个例子", "例子甲", "例子乙")
        model.judge_question.assert_not_called()
        assert alternate["confirmation_reason"] and not model.reviews
        text = submit("写出这个词的中文释义", "放弃", "放弃")
        assert text["objective_verdict"] is None and model.reviews == [("写出这个词的中文释义", "放弃", "用户作答")]


def test_open_answer_uses_rubric_without_reference_or_arbitration() -> None:
    model = BailianReviewer(api_key="offline-key")
    with TestClient(create_app(model, api_token="offline-token")) as client, patch.object(
        model, "_chat_with_retry",
        return_value=json.dumps({
            "correct_points": ["用户的公交例子支撑了观点"],
            "improvements": [],
            "extension_points": ["可以换一个交通出行的例子"],
        }),
    ) as model_call:
        body = {
            "question": "举例说明公共交通的一个好处。",
            "reference": "示例：地铁减少了堵车。",
            "answer": "公交车让学生更容易到校。",
            "assessment_mode": "open",
            "verify_reference": True,
            "rubric": ["例子具体", "例子能支持观点"],
        }
        result = client.post("/v1/reviews", headers={"Authorization": "Bearer offline-token"}, json=body)
        result.raise_for_status()
        assert result.json()["correct_points"] == ["用户的公交例子支撑了观点"]
        assert result.json()["example_answer"] == body["reference"]
        assert result.json()["extension_points"] == ["可以换一个交通出行的例子"]
        assert result.json()["weak_topics"] == [] and result.json()["feedback_separated"]
        assert not result.json()["verified_reference"]
        model_call.assert_called_once()
        messages, name, _ = model_call.call_args.args
        assert name == "rubric_review"
        assert json.loads(messages[-1]["content"]) == {
            "题目": body["question"], "评分标准": body["rubric"], "用户作答": body["answer"],
        }
