"""通过离线模型回退到内置题，再使用现有 Docker 镜像验收桌面判题。"""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import tkinter as tk

import httpx

from backend.app.db.history import HistoryStore
from backend.app.db.settings import SettingsStore
from backend.app.integrations.python_sandbox import _DOCKER, inspect_docker
from backend.app.services.practice import PracticeService
from backend.app.services.scheduler import PracticeScheduler
from backend.tests.test_api import FakeModel
from desktop.background import BackgroundPractice
from desktop.local_server import local_api
from desktop.practice_window import PracticeWindow
from desktop.tests.smoke import ManualClock, pump_until


def _write_code(window: PracticeWindow, source: str) -> None:
    window.answer.delete("1.0", "end")
    window.answer.insert("1.0", source)


def _judge(window: PracticeWindow, *, submit: bool = False) -> str:
    button = window.submit_button if submit else window.run_button
    button.invoke()
    assert window._code_pending, "判题任务没有启动"
    pump_until(window, lambda: not window._code_pending, timeout=30, what="Docker 判题完成")
    result = window.review_text if submit else window.preview_text
    return result.get("1.0", "end-1c")


def _running_cases() -> set[str]:
    names = subprocess.check_output(
        [*_DOCKER, "ps", "--filter", "name=popquiz-case-", "--format", "{{.Names}}"],
        text=True, timeout=4,
    )
    return set(names.splitlines())


def _check_judging(window: PracticeWindow, browser: httpx.Client, history: HistoryStore) -> None:
    assert "reminder_gaps" in window.code_exercise.signature
    failing_examples = (
        ("raise ValueError('invalid sample')", "运行错误"),
        ("import time; time.sleep(60)", "运行超时"),
        ("return 'x' * 100_000", "输出超限"),
    )
    for implementation, expected in failing_examples:
        _write_code(window, f"def reminder_gaps(times):\n    {implementation}")
        result = _judge(window)
        assert expected in result, result
        window.preview_button.invoke()
        assert history.list().items == ()
        print(f"PASS {expected}，运行示例不写入学习历史", flush=True)

    original = "def reminder_gaps(times):\n    return [3, 0, 7]"
    _write_code(window, original)
    assert "实际返回：[3, 0, 7]" in _judge(window)
    assert history.list().items == ()
    window.preview_button.invoke()
    result = _judge(window, submit=True)
    assert "答案错误" in result and "1/4" in result and "隐藏用例" in result, result
    assert result.count("输入：") == 1 and result.count("预期返回：") == 1

    window.continue_editing_button.invoke()
    assert window.get_answer() == original and window.submit_button.cget("text") == "重新提交"
    corrected = "def reminder_gaps(times):\n    return [end - start for start, end in zip(times, times[1:])]"
    _write_code(window, corrected)
    assert "实际返回：[3, 0, 7]" in _judge(window)
    window.preview_button.invoke()
    assert "4/4" in _judge(window, submit=True)
    latest, first = browser.get("/v1/settings/history").raise_for_status().json()["items"]
    assert latest["id"] != first["id"] and latest["question"] == first["question"]
    assert latest["answer"] == corrected and latest["review"]["code_verdict"] == "通过"
    assert first["answer"] == original and first["review"]["code_verdict"] == "答案错误"
    print("PASS 实际返回值、完整用例、隐藏用例展示和重新提交历史", flush=True)


def _check_cancellation(root: tk.Tk, window: PracticeWindow, history: HistoryStore) -> None:
    source = "def reminder_gaps(times):\n    import time\n    time.sleep(60)"
    _write_code(window, source)
    existing = _running_cases()
    window.submit_button.invoke()
    job = window._code_job
    assert job is not None
    containers: set[str] = set()

    def case_started() -> bool:
        containers.update(_running_cases() - existing)
        return bool(containers)

    pump_until(root, case_started, timeout=6, what="提交后的 Docker 容器启动")
    window.close()

    def case_cancelled() -> bool:
        result = job.take_result()
        if result is None:
            return False
        assert result.status == "cancelled", result
        return True

    pump_until(root, case_cancelled, timeout=10, what="判题取消")
    assert not (containers & _running_cases()), "判题容器没有退出"
    items = history.list().items
    assert len(items) == 2 and all(item.state == "reviewed" for item in items), items
    assert all(item.answer != source for item in items)
    print("PASS 关闭窗口取消判题、清理容器，只保留两次已完成的提交", flush=True)


def main() -> None:
    environment = inspect_docker()
    if environment.status != "ready":
        raise SystemExit(environment.detail)
    model = FakeModel()
    clock = ManualClock()
    stop = Event()
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        history = HistoryStore(folder / "history.db")
        settings = SettingsStore(folder / "settings.db")
        scheduler = PracticeScheduler(
            settings, PracticeService(model, history).generate_for_settings,
            clock=clock, choose_seconds=lambda *_: 60,
        )
        with local_api(model, scheduler=scheduler, web_root=folder, request_exit=stop.set, history=history) as backend:
            root = tk.Tk()
            root.withdraw()
            desktop = BackgroundPractice(root, scheduler, backend, stop, history)
            root.after(0, desktop.poll)
            try:
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    browser.get("/v1/settings").raise_for_status()
                    browser.put("/v1/settings", json={
                        "exercise_type": "python_ai", "enabled": True, "goal": "", "focus": "",
                        "code_topic": "lists",
                        "min_minutes": 1, "max_minutes": 1,
                    }).raise_for_status()
                    pump_until(root, lambda: scheduler.status().phase == "waiting", what="内置题备题")
                    clock.seconds += 60
                    pump_until(root, lambda: desktop.window is not None, what="桌面代码题")
                    window = desktop.window
                    assert window is not None
                    _check_judging(window, browser, history)
                    window.continue_editing_button.invoke()
                    _check_cancellation(root, window, history)
                    assert not model.goals and not model.reviews
            finally:
                stop.set()
                if desktop.window is not None:
                    desktop.window.close()
                root.destroy()


if __name__ == "__main__":
    main()
