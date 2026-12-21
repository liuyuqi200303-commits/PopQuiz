"""用独立的两组浏览器和设备会话验证账号隔离。"""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.shared import create_shared_app

from .test_api import FakeModel


def test_shared_accounts_and_device_reminders() -> None:
    with TemporaryDirectory() as directory, patch(
        "backend.app.services.scheduler._configured_test_interval", return_value=0,
    ):
        app = create_shared_app(Path(directory), model_factory=FakeModel)
        options = {"base_url": "https://popquiz.test"}
        with TestClient(app, **options) as alice, TestClient(app, **options) as bob, TestClient(app, **options) as device:
            settings = "/v1/settings"
            notes = f"{settings}/notes"
            history = f"{settings}/history"
            profile = f"{history}/profile"
            plan = f"{settings}/plan"
            assert device.get(plan).status_code == 401
            assert device.get(profile).status_code == 401
            password = "offline-password-123"
            assert device.get(settings).status_code == 401
            assert device.get(notes).status_code == 401
            assert device.post("/v1/device/poll").status_code == 401

            def credentials(user):
                return {"username": user, "password": password}

            def save_login(browser, user):
                result = browser.post("/v1/auth/register", json=credentials(user)).raise_for_status()
                assert result.status_code == 201 and result.json() == {"username": user}
                assert "HttpOnly" in result.headers["set-cookie"] and "Secure" in result.headers["set-cookie"]

            save_login(alice, "alice")
            save_login(bob, "bob")
            runs = f"{settings}/runs"
            assert device.get(runs).status_code == 401
            alice.post(f"{settings}/directions", json={"goal": "私有目标"}).raise_for_status()
            records = alice.get(runs).raise_for_status()
            assert records.json()[0]["name"] == "推荐学习方向" and "私有目标" not in records.text
            assert bob.get(runs).json() == []
            assert device.post("/v1/auth/register", json=credentials("ALICE")).status_code == 409
            assert device.post("/v1/auth/login", json={**credentials("bob"), "password": "wrong-pass"}).status_code == 401
            assert alice.get(settings, headers={"Origin": "https://different.test"}).status_code == 403

            for client, goal in ((alice, "Python 进程"), (bob, "英语词汇")):
                client.put(settings, json={
                    "goal": goal, "focus": "练习", "enabled": True, "min_minutes": 1, "max_minutes": 1,
                    "daily_minutes": 30 if client is alice else 15,
                }).raise_for_status()
            assert alice.get(settings).json()["settings"]["goal"] == "Python 进程"
            assert bob.get(settings).json()["settings"]["goal"] == "英语词汇"
            stale_tab = bob.get(settings, headers={"X-PopQuiz-Account": "alice"})
            assert stale_tab.status_code == 409 and stale_tab.headers["X-PopQuiz-Session"] == "changed"

            alice_note = alice.post(notes, json={"name": "alice.md", "text": "# 土星环\n冰粒组成。"}).raise_for_status().json()
            bob_note = bob.post(notes, json={"name": "bob.md", "text": "# 云南菜\n酸辣鲜香。"}).raise_for_status().json()
            assert alice.get(notes).json() == [alice_note] and bob.get(notes).json() == [bob_note]
            assert bob.delete(f"{notes}/{alice_note['id']}").status_code == 404

            def device_session(user):
                token = device.post("/v1/device/login", json=credentials(user)).raise_for_status().json()["token"]
                return {"Authorization": f"Bearer {token}"}

            alice_device = device_session("alice")
            bob_device = device_session("bob")
            alice.post("/v1/auth/logout").raise_for_status()
            assert alice.get(history).status_code == 401

            def claim(headers):
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    packet = device.post("/v1/device/poll", headers=headers).raise_for_status().json()
                    if packet["reminder"]:
                        return packet["reminder"]
                    time.sleep(0.05)
                raise AssertionError("桌面端没有收到提醒")

            first, second = claim(alice_device), claim(bob_device)
            assert "Python 进程" in first["due"]["question"]["prompt"]
            assert "英语词汇" in second["due"]["question"]["prompt"]
            assert first["id"] != second["id"]
            assert device.post("/v1/device/poll", headers=device_session("alice")).status_code == 409
            assert device.get(settings, headers=alice_device).status_code == 401
            assert bob.post("/v1/device/poll").status_code == 401

            attempt = {"id": "alice-attempt", "goal": "Python 进程", "focus": "练习", "answer": "我的答案",
                       "question": first["due"]["question"], "state": "pending",
                       "created_at": datetime.now(timezone.utc).isoformat()}
            for _ in range(2):
                device.post("/v1/device/attempts", headers=alice_device, json=attempt).raise_for_status()
            reply = device.post("/v1/reviews", headers=alice_device, json={
                "question": attempt["question"]["prompt"], "reference": attempt["question"]["reference"],
                "answer": attempt["answer"], "verify_reference": True,
            }).raise_for_status().json()
            device.post("/v1/device/attempts/alice-attempt/review", headers=alice_device,
                        json={"result": reply}).raise_for_status()
            assert not bob.get(history).json()["items"]
            assert bob.delete(f"{history}/alice-attempt").status_code == 404
            alice.post("/v1/auth/login", json=credentials("alice")).raise_for_status()
            entry, = alice.get(history).json()["items"]
            response = alice.get(plan).raise_for_status()
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["target"] == 10 and response.json()["submitted"] == 1
            other = bob.get(plan).raise_for_status().json()
            assert other["target"] == 5 and other["submitted"] == 0
            assert entry["answer"] == "我的答案" and entry["state"] == "reviewed"
            graded = {**attempt, "id": "profile-test", "state": "reviewed",
                      "review": {"objective_verdict": "correct"}}
            device.post("/v1/device/attempts", headers=alice_device, json=graded).raise_for_status()
            response = alice.get(profile).raise_for_status()
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["graded_attempts"] == 1 and "我的答案" not in response.text
            assert bob.get(profile).json()["graded_attempts"] == 0
            assert alice.get(profile, params={"focus": "其他"}).json()["topics"] == []
            alice.delete(f"{history}/profile-test").raise_for_status()
            assert alice.get(profile).json()["graded_attempts"] == 0
            assert alice.get(f"{settings}/device-status").json()["connected"]
            device.post("/v1/device/logout", headers=alice_device).raise_for_status()
            assert device.post("/v1/device/poll", headers=alice_device).status_code == 401
            assert not alice.get(f"{settings}/device-status").json()["connected"]
            assert bob.get(f"{settings}/device-status").json()["connected"]

        with TestClient(create_shared_app(Path(directory)), **options) as reopened:
            reopened.post("/v1/auth/login", json=credentials("alice")).raise_for_status()
            assert reopened.get(notes).json() == [alice_note]
            assert reopened.get(settings).json()["settings"]["goal"] == "Python 进程"
            assert len(reopened.get(history).json()["items"]) == 1
