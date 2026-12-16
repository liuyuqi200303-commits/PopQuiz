"""验证跨进程重建后仍可恢复收藏申请，并保持入库幂等。"""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from backend.app.db.favorites import FavoriteStore
from backend.app.db.history import HistoryStore
from backend.app.db.settings import SettingsStore
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.main import create_app
from backend.app.services.favorites import FavoriteService
from backend.app.services.scheduler import PracticeScheduler

from .test_api import FakeModel


def test_favorites_resume_cancel_and_replay() -> None:
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        history = HistoryStore(folder / "history.db")
        question = Question("选择题", "选择正确选项", "候选答案")
        history.add(PracticeAttempt(
            "first", "四级", "词汇", question, "作答原文", datetime.now(timezone.utc), "reviewed",
            ReviewResult(verified_reference="已核验答案"),
        ))

        def browser() -> TestClient:
            favorites = FavoriteService(FavoriteStore(folder / "favorites.db"), folder / "checkpoints.db")
            scheduler = PracticeScheduler(SettingsStore(folder / "settings.db"), lambda _goal: ())
            app = create_app(
                FakeModel(), scheduler=scheduler, web_root=folder, request_exit=lambda: None,
                history=history, favorites=favorites,
            )
            return TestClient(app, base_url="http://127.0.0.1:8765")

        path = "/v1/settings/favorites"
        with browser() as client:
            assert client.get(path).status_code == 403
            client.get("/v1/settings").raise_for_status()
            assert client.post(f"{path}/questions/missing").status_code == 404
            cancelled = client.post(f"{path}/questions/first").json()
            confirmed = client.post(f"{path}/questions/first").json()
            assert cancelled["request_id"] != confirmed["request_id"]
            assert client.get(path).json() == {"folder": "默认收藏夹", "items": []}

        with browser() as client:
            client.get("/v1/settings").raise_for_status()
            reject = f"{path}/requests/{cancelled['request_id']}"
            accept = f"{path}/requests/{confirmed['request_id']}"
            assert client.post(reject, json={"approved": False}).json() == {"saved": False}
            assert client.post(reject, json={"approved": True}).json() == {"saved": False}
            assert client.post(accept, json={"approved": "yes"}).status_code == 422
            assert client.post(accept, json={"approved": True}, headers={"Origin": "https://example.test"}).status_code == 403
            for _ in range(2):
                assert client.post(accept, json={"approved": True}).json() == {"saved": True}
            entry, = client.get(path).json()["items"]
            assert entry["attempt_id"] == "first" and entry["question"]["reference"] == "已核验答案"
            assert "answer" not in entry and "review" not in entry
            assert client.delete("/v1/settings/history/first").status_code == 204
            assert client.get(path).json()["items"] == [entry]
            assert client.delete(f"{path}/questions/first").status_code == 204
            assert client.post(accept, json={"approved": True}).json() == {"saved": False}
            assert client.get(path).json()["items"] == []
