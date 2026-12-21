"""设置写入、浏览器边界和持久化测试。"""

from pathlib import Path
import sqlite3
import subprocess
from contextlib import closing
from tempfile import TemporaryDirectory
from threading import Event
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from backend.app.db.settings import SettingsStore
from backend.app.domain.settings import PracticeSettings
from backend.app.domain.models import PracticeError, Question
from backend.app.integrations.bailian import BailianReviewer, MissingKeyReviewer
from backend.app.main import create_app
from backend.app.services.scheduler import PracticeScheduler

from .test_api import FakeModel


def test_web_runtime_environment() -> None:
    model = BailianReviewer(api_key="offline-secret", model="qwen4-max")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        scheduler = PracticeScheduler(SettingsStore(folder / "settings.db"), lambda _: ())
        app = create_app(model, scheduler=scheduler, web_root=folder, request_exit=lambda: None)
        with TestClient(app, base_url="http://127.0.0.1:8765") as client, patch.object(model, "_invoke") as invoke, patch(
            "backend.app.integrations.python_sandbox.subprocess.run",
        ) as docker:
            path = "/v1/settings/environment"
            assert client.get(path).status_code == 403
            client.get("/v1/settings").raise_for_status()
            assert client.get(path, headers={"Origin": "https://example.test"}).status_code == 403
            first = client.get(path).raise_for_status()
            assert first.json() == {"model": {"name": "qwen4-max", "status": "untested", "detail": ""}, "docker": None}
            assert "offline-secret" not in first.text and first.headers["Cache-Control"] == "no-store"
            invoke.assert_not_called()
            docker.assert_not_called()

            for code, stderr, expected in (
                (1, b"failed to connect to the docker API at npipe", "engine_offline"),
                (1, b"Error response from daemon: No such image: python:3.12-slim", "missing_image"),
                (0, b"", "ready"),
            ):
                docker.return_value = subprocess.CompletedProcess([], code, stdout=b"", stderr=stderr)
                state = client.get(path, params={"check_docker": True}).raise_for_status().json()
                assert state["docker"]["status"] == expected
                assert docker.call_args.args[0][-5:] == ["image", "inspect", "--format", "{{.Id}}", "python:3.12-slim"]
            docker.side_effect = FileNotFoundError
            assert client.get(path, params={"check_docker": True}).json()["docker"]["status"] == "missing_cli"
            invoke.assert_not_called()

            directions = "/v1/settings/directions"
            invoke.side_effect = PracticeError("API Key 无效（HTTP 401）。", retryable=False)
            assert client.post(directions, json={"goal": "口语"}).status_code == 502
            after_error = client.get(path).json()["model"]
            assert after_error["status"] == "failed" and "401" in after_error["detail"]
            invoke.side_effect = None
            invoke.return_value = AIMessage(content='{"directions":["听力","写作","阅读"]}')
            client.post(directions, json={"goal": "口语"}).raise_for_status()
            assert client.get(path).json()["model"] == {"name": "qwen4-max", "status": "available", "detail": ""}
            assert invoke.call_count == 2
        assert MissingKeyReviewer("qwen-plus").environment().status == "missing_key"
        assert MissingKeyReviewer("qwen-plus").environment().name == "qwen-plus"


def test_web_settings_access_and_persistence() -> None:
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "index.html").write_text("<title>PopQuiz</title>", encoding="utf-8")
        database = folder / "settings.sqlite3"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("""
                CREATE TABLE practice_settings (
                    id INTEGER PRIMARY KEY, goal TEXT NOT NULL,
                    min_minutes INTEGER NOT NULL, max_minutes INTEGER NOT NULL, enabled INTEGER NOT NULL
                )
            """)
            connection.execute("INSERT INTO practice_settings VALUES (1, '旧配置', 5, 15, 1)")
        store = SettingsStore(database)
        assert store.load() == PracticeSettings(goal="旧配置", enabled=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("UPDATE practice_settings SET exercise_type = 'python' WHERE id = 1")
        assert store.load() == PracticeSettings(goal="旧配置", enabled=True, exercise_type="python_ai")
        scheduler = PracticeScheduler(store, lambda _goal: ())
        exit_requested = Event()
        model = FakeModel()
        app = create_app(model, scheduler=scheduler, web_root=folder, request_exit=exit_requested.set)
        with TestClient(app, base_url="http://127.0.0.1:8765") as client:
            payload = {"goal": "雅思", "min_minutes": 3, "max_minutes": 10, "enabled": False, "focus": "口语"}
            assert client.get("/").text == "<title>PopQuiz</title>"
            assert client.put("/v1/settings", json=payload).status_code == 403
            old = client.get("/v1/settings").json()
            assert old["phase"] == "needs_confirmation" and old["settings"]["hybrid_retrieval"] is False
            assert old["settings"]["exercise_type"] == "python_ai"
            assert old["settings"]["code_topic"] == "random"
            assert [(skill["id"], skill["label"]) for skill in old["available_skills"]] == [
                ("standard", "主题练习"), ("python_ai", "Python 代码题"), ("flashcard", "知识卡"),
            ]
            legacy = client.put("/v1/settings", json={**payload, "exercise_type": "python"}).raise_for_status()
            assert legacy.json()["settings"]["exercise_type"] == "python_ai"
            code = {**payload, "exercise_type": "python_ai", "code_topic": "dicts"}
            assert client.put("/v1/settings", json={**code, "code_topic": "古文"}).status_code == 422
            saved_code = client.put("/v1/settings", json=code).raise_for_status().json()["settings"]
            assert saved_code["code_topic"] == store.load().code_topic == "dicts"
            assert (saved_code["goal"], saved_code["focus"]) == ("雅思", "口语")
            switched = client.put("/v1/settings", json={**saved_code, "exercise_type": "standard"})
            assert switched.raise_for_status().json()["settings"] == {**saved_code, "exercise_type": "standard"}
            assert client.put("/v1/settings", json=payload, headers={"Origin": "https://example.test"}).status_code == 403
            assert client.put("/v1/settings", json={**payload, "max_minutes": 2}).status_code == 422
            for minutes in (2, 181, 3.5, True):
                assert client.put("/v1/settings", json={**payload, "daily_minutes": minutes}).status_code == 422
            assert client.put("/v1/settings", json={**payload, "goal": "", "enabled": True}).status_code == 422
            assert client.put("/v1/settings", json={**payload, "focus": "", "enabled": True}).status_code == 422
            directions = client.post("/v1/settings/directions", json={"goal": "雅思"})
            assert directions.json() == {"directions": ["词汇辨析", "英文短文阅读", "练习用例子支持观点"]}
            invalid = client.post("/v1/settings/directions", json={"goal": "无效推荐"})
            assert invalid.status_code == 503 and "三个有效" in invalid.json()["message"]
            assert model.goals == [] and model.recommended == ["雅思", "无效推荐"]
            assert client.post("/v1/settings/show-question").status_code == 409
            assert client.put("/v1/settings", json=payload).json()["settings"] == {
                **payload, "hybrid_retrieval": False, "exercise_type": "standard", "code_topic": "random", "daily_minutes": 15,
            }
            payload["hybrid_retrieval"] = True
            payload["daily_minutes"] = 30
            response = client.put("/v1/settings", json=payload)
            assert response.status_code == 200 and response.json()["settings"] == {
                **payload, "exercise_type": "standard", "code_topic": "random",
            }
            assert client.post("/v1/settings/exit").status_code == 204
            assert exit_requested.is_set()

        assert SettingsStore(database).load() == PracticeSettings("雅思", 3, 10, False, "口语", True, daily_minutes=30)


def test_fixed_ten_second_test_interval() -> None:
    with TemporaryDirectory() as tmp:
        store = SettingsStore(Path(tmp) / "settings.sqlite3")
        clock = [0.0]
        question = Question("测试题", "给出例子。", "示例。")
        with patch.dict("os.environ", {"POPQUIZ_TEST_REMINDERS": "1"}):
            scheduler = PracticeScheduler(store, lambda _: (question,) * 5, clock=lambda: clock[0])
        settings = PracticeSettings("雅思", 5, 15, True, "口语")
        scheduler.save(settings)
        scheduler.tick()
        deadline = time.monotonic() + 3
        while scheduler.status().queued == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert scheduler.status().fixed_interval_seconds == 10
        assert scheduler.status().seconds_until_due == 10
        clock[0] = 9
        assert scheduler.take_due() is None
        clock[0] = 10
        assert scheduler.take_due().question == question
        clock[0] = 30
        assert scheduler.take_due() is None
        scheduler.finish_question()
        clock[0] = 39
        assert scheduler.take_due() is None
        clock[0] = 40
        assert scheduler.take_due().order == 2
        assert store.load() == settings

        with (
            patch.dict("os.environ", {"POPQUIZ_TEST_REMINDERS": "0"}),
            patch("backend.app.services.scheduler.random.randint", return_value=431) as choose,
        ):
            restored = PracticeScheduler(store, lambda _: (question,) * 5, clock=lambda: clock[0])
            with patch("backend.app.services.scheduler.threading.Thread") as worker:
                restored.tick()
                restored.refresh_questions()
                restored.tick()
                worker.assert_not_called()
            startup = restored.status()
            assert not restored.set_paused(False)
            assert startup.settings == settings
            assert startup.phase == "needs_confirmation" and startup.queued == 0
            assert startup.seconds_until_due is None and restored.take_due() is None
            choose.assert_not_called()
            restored.save(settings)
            restored.tick()
            deadline = time.monotonic() + 3
            while restored.status().queued == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            choose.assert_called_once_with(300, 900)
            assert restored.status().fixed_interval_seconds is None
            assert restored.status().seconds_until_due == 431
            assert restored.set_paused(True)
            clock[0] += 500
            restored.tick()
            assert restored.status().phase == "paused" and restored.take_due() is None
            assert restored.status().queued == 5 and store.load() == settings
            assert restored.set_paused(False)
            assert restored.status().seconds_until_due == 431
            clock[0] += 431
            assert restored.take_due().question == question
