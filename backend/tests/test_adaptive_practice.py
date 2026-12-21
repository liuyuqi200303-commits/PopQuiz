"""用临时账号历史和离线模型检验自适应出题。"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.app.db.history import HistoryStore
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.domain.settings import PracticeSettings
from backend.app.integrations.bailian import BailianReviewer
from backend.app.services.adaptive_practice import matched_targets, plan_targets
from backend.app.services.practice import PracticeService
from .test_api import FakeModel


def test_adaptive_practice() -> None:
    with TemporaryDirectory() as folder:
        store = HistoryStore(Path(folder) / "history.db")
        model = FakeModel()
        service = PracticeService(model, store)
        settings = PracticeSettings(goal="Agent", focus="检索")
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)

        def submit(index: int, correct: bool, topic: str = "RAG") -> None:
            store.add(PracticeAttempt(
                str(index), settings.goal, settings.focus, Question("题", "题干", "参考", (topic,)),
                "私人作答", start + timedelta(minutes=index), "reviewed",
                ReviewResult(objective_verdict="correct" if correct else "incorrect"),
            ))

        for i in range(4):
            submit(i, False)
        service.generate_for_settings(settings)
        assert model.targets[-1] == []
        submit(4, False)
        service.generate_for_settings(settings)
        basic = {"topic": "RAG", "difficulty": "基础"}
        medium = {"topic": "RAG", "difficulty": "中等"}
        assert model.targets[-1] == [basic, basic]
        assert "命中 0/2" in service.runs.recent()[0]["detail"]
        assert not plan_targets(store, "其他", "检索")
        assert not plan_targets(store, "Agent", "其他")
        assert not plan_targets(store, "Agent", "")

        for i in range(5, 10):
            submit(i, True)
        service.generate_for_settings(settings)
        assert model.targets[-1] == [basic, medium]
        for i in range(10, 13):
            submit(i, True)
        service.generate_for_settings(settings)
        assert model.targets[-1] == [medium]
        for i in range(13, 21):
            submit(i, True)
        service.generate_for_settings(settings)
        assert model.targets[-1] == [{"topic": "RAG", "difficulty": "进阶"}]

        for i in range(21, 31):
            submit(i, False, "召回" if i % 2 else "排序")
        targets = plan_targets(store, "Agent", "检索")
        assert {item["topic"] for item in targets} == {"召回", "排序"}
        both = Question("题", "题干", "参考", ("召回", "排序"), "基础")
        assert matched_targets(targets, (both,)) == 1
        assert matched_targets(targets, (both, both)) == 2

        # 使用实际百炼适配器拼装消息，在网络边界替换请求。
        reviewer = BailianReviewer(api_key="offline", base_url="https://example.test/v1")
        batch = model.generate_candidate_batch("检索")
        with patch.object(reviewer, "_learning_tool_messages", return_value=[]), \
                patch.object(reviewer, "_chat_with_retry", return_value=batch) as chat:
            result = PracticeService(reviewer, store).generate_for_settings(settings)
            assert len(result) == 5 and chat.call_count == 1
            messages = chat.call_args.args[0]
            assert json.loads(messages[1]["content"]) == {"学习目标": settings.generation_goal, "复习安排": targets}
            assert "私人作答" not in str(messages)
