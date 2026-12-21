"""用临时历史库检验知识画像，不读取真实用户记录。"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.db.history import HistoryStore
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.services.knowledge_profile import knowledge_profile


def test_knowledge_profile() -> None:
    with TemporaryDirectory() as tmp:
        store = HistoryStore(Path(tmp) / "history.sqlite3")
        assert knowledge_profile(store).accuracy is None
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        question = Question("题", "题干", "参考", ("RAG", " ｒａｇ ", "检索"))
        right = ReviewResult(objective_verdict="correct")
        wrong = ReviewResult(objective_verdict="incorrect")

        def add(index: int, result: ReviewResult, focus: str = "面试") -> None:
            store.add(PracticeAttempt(str(index), "Agent", focus, question, "隐私",
                                      start + timedelta(minutes=index), "reviewed", result))

        for i in range(5):
            add(i, wrong)
        for i in range(5, 20):
            add(i, right)
        first = knowledge_profile(store)
        assert first.graded_attempts == 20 and first.accuracy == 0.75
        assert len(first.topics) == 2
        rag = first.topics[0]
        assert rag.topic == "RAG" and rag.attempts == 20
        assert rag.mastery == "developing" and rag.trend == "stable"
        add(20, right)
        rag = knowledge_profile(store).topics[0]
        assert rag.recent_attempts == 20 and rag.recent_accuracy == 0.8 and rag.mastery == "proficient"
        for i in range(21, 26):
            add(i, wrong)
        assert knowledge_profile(store).topics[0].trend == "down"
        for i in range(26, 31):
            add(i, right)
        assert knowledge_profile(store).topics[0].trend == "up"

        add(31, ReviewResult(code_verdict="通过"), "代码")
        add(32, ReviewResult(code_verdict="答案错误"), "代码")
        for i, result in enumerate((
            ReviewResult(objective_verdict="unrecognized"), ReviewResult(code_verdict="运行错误"),
            ReviewResult(objective_verdict="correct", degraded=True),
            ReviewResult(objective_verdict="incorrect", confirmation_reason="未核实"),
            ReviewResult(supplement_points=("建议",)),
        ), 33):
            add(i, result, "代码")
        code = knowledge_profile(store, "Agent", "代码")
        assert code.graded_attempts == 2 and code.accuracy == 0.5
        assert code.topics[0].mastery == "insufficient" and code.topics[0].trend is None
        assert not knowledge_profile(store, "其他").topics
        assert store.delete("32")
        assert knowledge_profile(HistoryStore(store.database), focus="代码").accuracy == 1
