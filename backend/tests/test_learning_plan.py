"""固定日期和历史验证每日建议，不使用网络或真实账号。"""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.db.history import HistoryStore
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.domain.settings import PracticeSettings
from backend.app.services.learning_plan import PlanItem, daily_plan


def test_daily_plan() -> None:
    with TemporaryDirectory() as folder:
        store = HistoryStore(Path(folder) / "history.db")
        settings = PracticeSettings(goal="英语", focus="阅读")
        day = date(2026, 12, 20)
        midnight = datetime.combine(day, time.min).astimezone()
        assert daily_plan(store, PracticeSettings(), day) is None
        for skill in ("flashcard", "python_ai"):
            assert daily_plan(store, replace(settings, exercise_type=skill), day) is None
        fresh = daily_plan(store, settings, day)
        assert fresh.target == fresh.remaining_general == 5 and not fresh.remaining_review
        question = Question("题", "题干", "参考", ("词义", "语境"))
        attempt = PracticeAttempt("today", "英语", "阅读", question, "作答", midnight, "pending")
        for i in range(1, 6):
            store.add(replace(attempt, id=str(i), created_at=midnight - timedelta(minutes=i),
                              state="reviewed", review=ReviewResult(objective_verdict="incorrect")))
        store.add(replace(attempt, id="skip", state="skipped"))
        store.add(replace(attempt, id="other", focus="写作"))
        store.add(replace(attempt, id="code", question=replace(question, code_id="test")))
        store.add(replace(attempt, id="card", question=replace(question, kind="card")))
        store.add(replace(attempt, id="tomorrow", created_at=midnight + timedelta(days=1)))
        before = daily_plan(store, settings, day)
        assert before.submitted == 0 and before.remaining_general == 3
        assert before.remaining_review == [PlanItem("词义", "基础", 1), PlanItem("语境", "基础", 1)]
        store.add(attempt)
        after = daily_plan(store, settings, day)
        assert after.submitted == 1 and len(after.remaining_review) == 1 and after.remaining_general == 3
        done = daily_plan(store, replace(settings, daily_minutes=4), day)
        assert done.target == 1 and not done.remaining_review and not done.remaining_general
        store.delete("today")
        store.delete("1")
        assert daily_plan(store, settings, day) == fresh
