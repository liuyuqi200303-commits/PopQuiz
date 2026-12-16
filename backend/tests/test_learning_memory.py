"""验证 LangGraph 只使用当前方向中反复出现的有效薄弱点。"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from backend.app.db.history import HistoryStore
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.domain.settings import PracticeSettings
from backend.app.integrations.bailian import BailianReviewer
from backend.app.services.practice import PracticeService

from .test_api import FakeModel


def test_memory_guides_next_batch_for_matching_direction() -> None:
    with TemporaryDirectory() as tmp:
        history = HistoryStore(Path(tmp) / "history.db")
        model = FakeModel()
        practice = PracticeService(model, history)
        now = datetime.now(timezone.utc)
        settings = PracticeSettings(goal="雅思", focus="观点写作")
        question = Question("写作", "给出观点和例子。", "观点与例证")

        def reviewed(attempt_id, topics, *, focus=settings.focus, age=0, degraded=False, separated=True, corrections=True):
            history.add(PracticeAttempt(
                attempt_id, settings.goal, focus, question, "私人作答原文",
                now - timedelta(days=age), "reviewed",
                ReviewResult(
                    supplement_points=("缺少题目要求的例子",) if corrections else (),
                    extension_points=("换一种措辞",), degraded=degraded, weak_topics=topics,
                    feedback_separated=separated,
                ),
            ))

        practice.generate_for_settings(settings)
        assert model.review_topics[-1] == ()
        reviewed("one", ("观点举例", "观点举例", "只出现一次", "只出现一次"))
        practice.generate_for_settings(settings)
        assert model.review_topics[-1] == ()

        reviewed("two", ("观点举例。",))
        reviewed("different-focus", ("只出现一次", "异主题"), focus="阅读")
        reviewed("old", ("只出现一次",), age=60)
        reviewed("unstructured", ("只出现一次",), degraded=True)
        reviewed("legacy", ("只出现一次",), separated=False)
        reviewed("optional-only", ("只出现一次",), corrections=False)
        history.add(PracticeAttempt(
            "skip", settings.goal, settings.focus, question, "", now, "skipped",
            ReviewResult(supplement_points=("不要使用跳过记录",), weak_topics=("只出现一次",)),
        ))

        batch = practice.generate_for_settings(settings)
        assert model.review_topics[-1] == ("观点举例",)
        assert "私人作答原文" not in model.goals[-1]
        assert len(batch) == 5
        assert [item for item in batch if "观点举例" in item.tags] == [batch[0]]

        practice.generate_for_settings(PracticeSettings(goal="雅思", focus="阅读"))
        assert model.review_topics[-1] == ()
        history.delete("two")
        practice.generate_for_settings(settings)
        assert model.review_topics[-1] == ()


def test_model_selects_one_scoped_learning_tool() -> None:
    with TemporaryDirectory() as tmp:
        history = HistoryStore(Path(tmp) / "history.db")
        settings = PracticeSettings(goal="雅思", focus="观点写作")
        now = datetime.now(timezone.utc)

        def add(title, topic, age, *, goal=settings.goal, focus=settings.focus, state="reviewed",
                corrected=True, separated=True, degraded=False, unverified=False):
            history.add(PracticeAttempt(
                title, goal, focus, Question(title, "题干原文", "私人参考答案"),
                "私人作答原文", now - timedelta(days=age), state,
                ReviewResult(
                    supplement_points=("私人点评内容",) if corrected else (),
                    weak_topics=(topic,), feedback_separated=separated, degraded=degraded,
                    confirmation_reason="无法核验" if unverified else "",
                    extension_points=("可选建议",),
                ),
            ))

        add("改写观点句", "明确立场", 1)
        add("读书是否有益", "观点举例", 2)
        add("运动是否有益", "观点举例", 3)
        add("更早的句式题", "句式改写", 4)
        add("超出时间窗口", "过期标签", 45)
        add("其他方向", "阅读定位", 0, focus="阅读")
        add("其他目标", "其他技能", 0, goal="托福")
        add("跳过题目", "跳过标签", 0, state="skipped")
        add("待点评", "待点评标签", 0, state="pending")
        add("点评失败", "失败标签", 0, state="failed")
        add("只有拓展建议", "可选建议", 0, corrected=False)
        add("旧版点评", "旧版点评", 0, separated=False)
        add("降级点评", "降级点评", 0, degraded=True)
        add("核验无结论", "未核验", 0, unverified=True)

        def tool_call(name="get_weak_topics", arguments="{}", call_id="call_offline"):
            return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}

        scenarios = (
            ([tool_call()], {"需要复习的技能": ["观点举例"]}, ("观点举例",)),
            ([tool_call(name="get_recent_mistakes")], {"近期错题": [
                {"题目": "改写观点句", "需要复习的技能": ["明确立场"]},
                {"题目": "读书是否有益", "需要复习的技能": ["观点举例"]},
                {"题目": "运动是否有益", "需要复习的技能": ["观点举例"]},
            ]}, ("明确立场", "观点举例")),
            ([], None, ()),
            ([tool_call(name="delete_history")], None, ()),
            ([tool_call(name="get_recent_mistakes", arguments='{"focus": "阅读"}')], None, ()),
            ([tool_call(arguments="{")], None, ()),
            ([tool_call(), tool_call(name="get_recent_mistakes", call_id="second")], None, ()),
        )
        service = PracticeService(BailianReviewer(api_key="offline", base_url="https://example.test/v1"), history)
        for calls, expected_result, expected_topics in scenarios:
            requests = []

            def send(_client, request, **_options):
                payload = json.loads(request.content)
                requests.append(payload)
                message = {"role": "assistant"}
                if len(requests) == 1:
                    assert payload["tool_choice"] == "auto"
                    functions = {tool["function"]["name"]: tool["function"] for tool in payload["tools"]}
                    assert functions.keys() == {"get_weak_topics", "get_recent_mistakes"}
                    for function in functions.values():
                        assert function["parameters"]["properties"] == {}
                        assert function["parameters"]["additionalProperties"] is False
                    assert "response_format" not in payload
                    message.update(content=None if calls else "跳过", tool_calls=calls)
                else:
                    assert len(requests) == 2
                    assert "tools" not in payload and "tool_choice" not in payload
                    assert payload["response_format"]["type"] == "json_schema"
                    schema = payload["response_format"]["json_schema"]["schema"]
                    question_array = schema["properties"]["questions"]
                    assert question_array["minItems"] == question_array["maxItems"] == 5
                    assert question_array["items"]["properties"]["rubric"]["maxItems"] == 4
                    if expected_result is not None:
                        assistant, tool = payload["messages"][-2:]
                        assert assistant["role"] == "assistant" and assistant["tool_calls"] == calls
                        assert tool["role"] == "tool" and tool["tool_call_id"] == calls[0]["id"]
                        result = json.loads(tool["content"])
                        assert result == expected_result
                        if "近期错题" in result:
                            topics = tuple(dict.fromkeys(
                                topic for row in result["近期错题"] for topic in row["需要复习的技能"]
                            ))[:2]
                        else:
                            topics = tuple(result["需要复习的技能"])
                    else:
                        assert [msg["role"] for msg in payload["messages"]] == ["system", "user"]
                        topics = ()
                    assert topics == expected_topics
                    raw = FakeModel().generate_candidate_batch(
                        settings.generation_goal, learning_tools={"get_weak_topics": lambda: {"需要复习的技能": topics}},
                    )
                    message["content"] = raw
                for private in ("私人作答原文", "私人点评内容", "私人参考答案", "题干原文", "阅读定位", "其他技能"):
                    assert private not in json.dumps(payload, ensure_ascii=False)
                return httpx.Response(200, json={
                    "id": "offline", "object": "chat.completion", "created": 0, "model": "qwen4-max",
                    "choices": [{
                        "index": 0, "message": message,
                        "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                    }],
                }, request=request)

            with (
                patch.object(httpx.Client, "send", autospec=True, side_effect=send),
                patch.object(history, "recent_reviews", wraps=history.recent_reviews) as read,
                patch.object(history, "recent_titled_reviews", wraps=history.recent_titled_reviews) as read_titled,
            ):
                batch = service.generate_for_settings(settings)
                assert len(batch) == 5 and len(requests) == 2
                method = calls[0]["function"]["name"] if expected_result is not None else None
                for mock, name in ((read, "get_weak_topics"), (read_titled, "get_recent_mistakes")):
                    if method == name:
                        assert mock.call_count == 1 and mock.call_args.args == (settings.goal, settings.focus)
                    else:
                        mock.assert_not_called()
                assert tuple(item.tags[0] for item in batch if item.tags != ("模拟",)) == expected_topics
