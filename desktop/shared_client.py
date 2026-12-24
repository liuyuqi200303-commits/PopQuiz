"""连接共享站点并在本机显示登录账号的练习提醒。"""

from dataclasses import asdict
from queue import Empty, Queue
from threading import Event, Lock, Thread
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.parse import urlsplit

import httpx
from pydantic import TypeAdapter

from backend.app.domain.code_bank import CodeExercise
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import PracticeError, ReviewResult
from backend.app.services.scheduler import ScheduledQuestion

from .api_client import PracticeApiClient
from .background import BackgroundPractice
from .launcher import enable_dpi_awareness

_DUE = TypeAdapter(ScheduledQuestion)
_CODE = TypeAdapter(CodeExercise)
_ATTEMPT = TypeAdapter(PracticeAttempt)


class SharedDevice(PracticeApiClient):
    """将局部调度与写记录请求放在工作线程，Tk 只处理窗口。"""

    def __init__(self, url: str, token: str, username: str, stop: Event) -> None:
        super().__init__(url, token, f"PopQuiz · {username}", timeout=45)
        self.stop_event = stop
        self._wake = Event()
        self._lock = Lock()
        self._writes: Queue[tuple[str, dict]] = Queue()
        self._delivery: tuple[str, ScheduledQuestion, CodeExercise | None] | None = None
        self._shown_id = ""
        self._reveal = False
        self.error = ""
        self._worker = Thread(target=self._poll, name="popquiz-shared-device", daemon=True)
        self._worker.start()

    def _enqueue(self, path: str, body: dict) -> None:
        self._writes.put((f"/v1/device/{path}", body))
        self._wake.set()

    def _poll(self) -> None:
        pending = None
        try:
            while not self.stop_event.is_set() or pending or not self._writes.empty():
                try:
                    if pending is None:
                        try:
                            pending = self._writes.get_nowait()
                        except Empty:
                            pass
                    if pending:
                        self._post(*pending, timeout=3)
                        pending = None
                        continue
                    packet = self._post("/v1/device/poll", {}, timeout=3)
                    reminder = packet["reminder"]
                    with self._lock:
                        self._reveal |= packet["reveal"]
                        if reminder and reminder["id"] != self._shown_id:
                            self._delivery = (reminder["id"], _DUE.validate_python(reminder["due"]),
                                              _CODE.validate_python(reminder["code"]) if reminder["code"] else None)
                except PracticeError as exc:
                    if not exc.retryable or self.stop_event.is_set():
                        self.error = str(exc)
                        self.stop_event.set()
                        break
                except (ValueError, TypeError, KeyError):
                    self.error = "共享站点返回了无法识别的练习数据。请检查桌面端与服务端版本。"
                    self.stop_event.set()
                    break
                self._wake.wait(1)
                self._wake.clear()
        finally:
            try:
                self._post("/v1/device/logout", {}, timeout=2)
            except PracticeError:
                pass

    def take_due(self) -> ScheduledQuestion | None:
        with self._lock:
            if self._delivery is None or self._delivery[0] == self._shown_id:
                return None
            self._shown_id = self._delivery[0]
            return self._delivery[1]

    def take_window_request(self) -> bool:
        with self._lock:
            reveal, self._reveal = self._reveal, False
            return reveal

    def finish_question(self) -> None:
        with self._lock:
            if self._shown_id:
                self._enqueue("finish", {"id": self._shown_id})
                self._delivery = None

    def code_exercise(self, code_id: str) -> CodeExercise | None:
        with self._lock:
            exercise = self._delivery[2] if self._delivery else None
            return exercise if exercise and exercise.question.code_id == code_id else None

    def add(self, attempt: PracticeAttempt) -> None:
        self._enqueue("attempts", _ATTEMPT.dump_python(attempt, mode="json"))

    def complete_review(self, attempt_id: str, result: ReviewResult | None) -> None:
        self._enqueue(f"attempts/{attempt_id}/review", {"result": asdict(result) if result else None})

    def save_code_feedback(self, attempt_id: str, result: ReviewResult) -> None:
        self._enqueue(f"attempts/{attempt_id}/code-feedback", asdict(result))

    def stop(self) -> None:
        self.stop_event.set()
        self._wake.set()

    def wait(self) -> None:
        self._worker.join(timeout=6)
        if self._worker.is_alive() or not self._writes.empty():
            self.error = "退出前没能确认所有作答均已同步，请在网页历史中核对。"


def validate_server_url(value: str) -> str:
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
        or parsed.path not in ("", "/") or (
            parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"})
        )
    ):
        raise ValueError("请输入 HTTPS 站点地址。本机测试可使用 HTTP 回环地址。")
    return value.rstrip("/")


def main(url: str = "") -> None:
    from .windows_exit import watch_uninstall

    enable_dpi_awareness()
    root = tk.Tk()
    watch_uninstall(root, root.quit)
    root.withdraw()
    login = tk.Toplevel(root)
    login.title("连接 PopQuiz 共享站点")
    login.resizable(False, False)
    form = ttk.Frame(login, padding=18)
    form.pack(fill="both", expand=True)
    address = tk.StringVar(value=url)
    username = tk.StringVar()
    password = tk.StringVar()
    status = tk.StringVar()
    device: SharedDevice | None = None
    results: Queue[tuple[str, dict]] = Queue()
    for row, (label, value, hidden) in enumerate((
        ("站点地址", address, False), ("用户名", username, False), ("密码", password, True),
    )):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
        entry = ttk.Entry(form, textvariable=value, width=38, show="*" if hidden else "")
        entry.grid(row=row, column=1, sticky="ew", pady=5)

    def connect() -> None:
        try:
            target = validate_server_url(address.get().strip())
        except ValueError as exc:
            status.set(str(exc))
            return
        credentials = {"username": username.get().strip(), "password": password.get()}
        password.set("")
        button.configure(state="disabled")
        status.set("正在登录…")

        def request_login() -> None:
            try:
                with httpx.Client(timeout=10, trust_env=False) as client:
                    response = client.post(f"{target}/v1/device/login", json=credentials)
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload.get("token"), str) or not isinstance(payload.get("username"), str):
                        raise ValueError("站点响应无效")
                    results.put((target, payload))
            except (httpx.HTTPError, ValueError, AttributeError):
                results.put(("", {}))

        Thread(target=request_login, name="popquiz-device-login", daemon=True).start()
        root.after(100, finish_login)

    def finish_login() -> None:
        nonlocal device
        try:
            target, payload = results.get_nowait()
        except Empty:
            root.after(100, finish_login)
            return
        if not target:
            status.set("登录失败，请检查站点地址和账号密码。")
            button.configure(state="normal")
            return
        login.destroy()
        stop = Event()
        device = SharedDevice(target, payload["token"], payload["username"], stop)
        desktop = BackgroundPractice(root, device, device, stop, device, practice=device)
        root.after(0, desktop.poll)
        messagebox.showinfo("PopQuiz", "桌面端已登录，将按网页里的设置接收提醒。", parent=root)

    ttk.Label(form, textvariable=status, wraplength=350).grid(row=3, columnspan=2, sticky="w", pady=(8, 0))
    button = ttk.Button(form, text="登录桌面端", command=connect)
    button.grid(row=4, column=1, sticky="e", pady=(10, 0))
    login.protocol("WM_DELETE_WINDOW", root.quit)
    try:
        root.mainloop()
    finally:
        if device is not None:
            device.stop()
            device.wait()
            if device.error:
                messagebox.showwarning("PopQuiz 桌面连接", device.error, parent=root)
        root.destroy()
