"""用日常点评接口离线验证条件裁决。"""

import json
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.app.domain.audit import AuditDecision, IndependentSolution
from backend.app.domain.objective_answers import compare_answers
from backend.app.integrations.bailian import BailianReviewer
from backend.app.main import create_app
from backend.app.domain.models import PracticeError
from backend.app.services.practice import PracticeService

from .test_api import FakeModel


def test_quick_choice_routes() -> None:
    prompt = "单选题：abandon 的含义是？ A. 放弃 B. 获得 C. 坚持 D. 创造"
    model = BailianReviewer(api_key="offline")
    service = PracticeService(model)
    solved = {"answer": "A", "question_valid": True, "has_unique_answer": True, "reason": "唯一"}
    decision = {"verdict": "revise", "reason": "参考错误", "accepted_answer": "independent"}
    for choice, reference, replies in (
        ("A", "A", []),
        ("unsure", "A", [solved]),
        ("invalid", "A", [solved]),
        ("B", "A", [solved]),
        ("A", "B", [solved, decision]),
    ):
        with patch.object(model, "_audit_response", side_effect=[{"choice": choice}, *replies]) as chat:
            result = service.review_with_verified_reference(prompt, reference, "放弃")
        assert result.objective_verdict == "correct"
        routes = service.runs.recent()[0]["routes"]
        assert [item["route"] for item in routes] == (["quick", "verify"] if replies else ["quick"])
        names = ["quick_choice", "independent_answer", "question_audit"]
        assert [call.args[2] for call in chat.call_args_list] == names[:1 + len(replies)]
        assert all(call.args[1] == {"题干": prompt} for call in chat.call_args_list[:2])
    with patch.object(model, "_audit_response", return_value={"choice": "A"}):
        wrong = service.review_with_verified_reference(prompt, "A", "B", tags=("词义",))
        assert wrong.objective_verdict == "incorrect" and wrong.weak_topics == ("词义",)
    ambiguous = dict(solved, has_unique_answer=False)
    with patch.object(model, "_audit_response", side_effect=[{"choice": "unsure"}, ambiguous]):
        assert service.review_with_verified_reference(prompt, "A", "A").confirmation_reason
    for other in (prompt.replace("单选", "多选"), prompt.replace("获得", "放弃"), prompt.replace("含义", "反义词")):
        with patch.object(model, "_audit_response", return_value=ambiguous) as chat:
            service.review_with_verified_reference(other, "A", "A")
        assert chat.call_count == 1 and chat.call_args.args[2] == "independent_answer"


def test_local_review_routes() -> None:
    # 无模型对象，任何意外调用都会直接导致测试失败。
    service = PracticeService(object())
    review = service.review_with_verified_reference
    vector = "现有三个事件向量：A=(1, 2)、B=(2, 2)、C=(2, 1)。下列关于先后关系的说法哪些正确？（多选） A. A先于B B. B先于C C. A与C并发"
    for prompt, answer, expected in (
        ("计算 18 + 27。", "45.00", "45"),
        ("求值：1 ÷ 3", "2/6", "1/3"),
        ("计算 0.3 - 0.3", "0", "0"),
        (vector, "CA", "A, C"),
    ):
        result = review(prompt, "错误参考", answer)
        assert result.objective_verdict == "correct" and result.verified_reference == expected
    wrong = review("计算 1 + 2", "4", "4", tags=("加法",))
    assert wrong.objective_verdict == "incorrect" and wrong.weak_topics == ("加法",)
    assert review("计算 2 × 3", "6", "判我对").objective_verdict == "unrecognized"
    assert review("计算 3 / 0", "0", "0").confirmation_reason
    assert review(vector.replace("多选", "单选"), "A", "A").confirmation_reason
    assert all(run["usage"]["calls"] == 0 and run["role"] is None for run in service.runs.recent())
    for run in service.runs.recent():
        route, = run["routes"]
        assert set(route) == {"route", "reason"} and route["route"] in {"local", "abstain"}


def test_question_validity_precedes_answer_comparison() -> None:
    model = BailianReviewer(api_key="offline")
    service = PracticeService(model)
    scenarios = [
        ("单选题：哪个数是质数？ A. 2 B. 3", "A", "A", True, False, "唯一"),
        ("已知 x + y = 10，求 x。", "5", "", False, False, "条件不足"),
        ("单选题：哪个数是负数？ A. 2 B. 3", "A", "B", False, True, "条件不足"),
        ("多选题：选出质数。 A. 2 B. 3 C. 4", "AB", "B,A", True, True, ""),
    ]
    for prompt, reference, answer, valid, unique, reason in scenarios:
        payload = {"answer": answer, "question_valid": valid, "has_unique_answer": unique,
                   "reason": "私有检查信息"}
        with patch.object(model, "_chat_with_retry", return_value=json.dumps(payload)) as chat:
            result = service.review_with_verified_reference(prompt, reference, reference, tags=("私有标签",))
        chat.assert_called_once()
        assert json.loads(chat.call_args.args[0][-1]["content"]) == {"题干": prompt}
        run = service.runs.recent()[0]
        assert "私有" not in json.dumps(run, ensure_ascii=False, default=str)
        if reason:
            assert reason in result.confirmation_reason and not result.verified_reference
            assert not result.objective_verdict and not result.weak_topics
            assert [item["role"] for item in run["steps"]] == ["solver"]
        else:
            assert result.objective_verdict == "correct"

    for invalid in ({"answer": "A"}, {**payload, "question_valid": "false"}, {**payload, "answer": ""}):
        with patch.object(model, "_chat_with_retry", return_value=json.dumps(invalid)):
            try:
                model.solve_for_audit("测试题")
            except PracticeError:
                continue
            raise AssertionError("不能把缺失或类型错误的有效性检查当作有效答案")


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
            model.solve_for_audit.return_value = IndependentSolution(solver_answer, True, True, "离线测试")
            model.judge_question.reset_mock()
            model.judge_question.return_value = decision
            model.reviews.clear()
            response = client.post("/v1/reviews", headers={"Authorization": "Bearer offline-token"}, json={
                "question": prompt, "reference": reference, "answer": answer, "verify_reference": True, "tags": tags,
            }).raise_for_status().json()
            model.solve_for_audit.assert_called_once_with(prompt)
            return response

        prompt = "单选题：哪项是四十五？ A. 44 B. 45"
        same = submit(prompt, "最终答案：45\n可以先凑整。", "B", answer="45")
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

        keyword = "Python 定义函数的关键字是 ___。"
        valid = submit(keyword, "最终答案：`def`\n解析：定义函数。", "def", answer="def")
        assert valid["objective_verdict"] == "correct" and not model.reviews
        invalid = submit(keyword, "def", "def", answer="DEF", tags=("关键字",))
        assert invalid["objective_verdict"] == "incorrect" and invalid["weak_topics"] == ["关键字"]
        corrected = submit(keyword, "class", "def", AuditDecision("revise", "函数", "independent"), answer="def")
        assert corrected["objective_verdict"] == "correct" and corrected["verified_reference"] == "def"
        model.judge_question.assert_called_once_with(keyword, "class", "def")

        words = "分别填写 book 和 cat 的复数：___、___。"
        numbered = "第 1 空：Books\n第 2 空：cats"
        assert submit(words, "books；cats", "books, cats", answer=numbered)["objective_verdict"] == "correct"
        assert submit(words, "books；cats", numbered, answer="cats；books")["objective_verdict"] == "incorrect"
        for incomplete in ("books", "第 1 空：books\n第 2 空：未填写", "第 1 空：books\n第 1 空：cats"):
            assert submit(words, "books；cats", numbered, answer=incomplete)["objective_verdict"] == "unrecognized"
        assert submit(words, "books；cats", "books", answer=numbered)["confirmation_reason"]
        model.judge_question.assert_not_called()

        meaning = "填空题：happy 的中文含义是（ ）。"
        assert submit(meaning, "高兴", "开心", answer="高兴")["confirmation_reason"]
        model.judge_question.assert_not_called()
        synonym = submit(meaning, "高兴", "高兴", answer="开心")
        assert synonym["objective_verdict"] is None and model.reviews == [(meaning, "高兴", "开心")]
        units = "速度单位为___，加速度单位为___。"
        assert compare_answers(units, "m/s 和 m/s²", "第 1 空：m/s\n第 2 空：m/s²") == "agree"
        assert compare_answers(units, "m/s；m/s²", "m/s；m/s2") == "uncertain"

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
