"""学习历史的离线接口和存储验证。"""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from backend.app.db.history import HistoryStore
from backend.app.db.settings import SettingsStore
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.main import create_app
from backend.app.services.scheduler import PracticeScheduler

from .test_api import FakeModel


def test_history_filters_delete_and_reload() -> None:
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        history = HistoryStore(folder / "history.db")
        question = Question("举例", "写一句例子。", "例如，……", ("举例",))
        history.add(PracticeAttempt(
            "first", "雅思", "用例子支撑观点", question, "我的例子。",
            datetime(2026, 12, 1, 16, 0, tzinfo=timezone.utc), "pending",
        ))
        history.add(PracticeAttempt(
            "second", "四级", "词汇", question, "",
            datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc), "skipped",
        ))
        feedback = ReviewResult(correct_points=("观点清楚",), supplement_points=("可补一个具体细节",))
        history.complete_review("first", feedback)
        reopened = HistoryStore(folder / "history.db")
        scheduler = PracticeScheduler(SettingsStore(folder / "settings.db"), lambda _goal: ())
        app = create_app(
            FakeModel(), scheduler=scheduler, web_root=folder, request_exit=lambda: None, history=reopened,
        )
        path = "/v1/settings/history"
        with TestClient(app, base_url="http://127.0.0.1:8765") as browser:
            assert browser.get(path).status_code == 403
            browser.get("/v1/settings").raise_for_status()
            page = browser.get(path, params={"limit": 1}).json()
            assert page["has_more"] and page["items"][0]["state"] == "skipped"
            by_date = browser.get(path, params={
                "from_at": "2026-12-02T00:00:00+08:00",
                "before_at": "2026-12-03T00:00:00+08:00",
                "goal": "支撑",
            }).json()
            assert not by_date["has_more"] and len(by_date["items"]) == 1
            saved = by_date["items"][0]
            assert saved["id"] == "first" and saved["answer"] == "我的例子。"
            assert saved["state"] == "reviewed" and saved["review"]["correct_points"] == ["观点清楚"]
            assert browser.delete(f"{path}/first", headers={"Origin": "https://example.test"}).status_code == 403
            assert browser.delete(f"{path}/first").status_code == 204
            reopened.complete_review("first", feedback)
            assert browser.get(path, params={"goal": "雅思"}).json()["items"] == []
        assert [item.id for item in HistoryStore(folder / "history.db").list().items] == ["second"]
