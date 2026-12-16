"""Windows 托盘使用独立消息循环，窗口操作交回 Tk 主线程。"""

from contextlib import contextmanager
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Event
from typing import Iterator

from .background import BackgroundPractice

ICON_PATH = Path(__file__).with_name("popquiz.ico")


@contextmanager
def system_tray(desktop: BackgroundPractice) -> Iterator[None]:
    if sys.platform != "win32":
        yield
        return

    from PIL import Image
    from pystray import Icon, Menu, MenuItem

    commands: SimpleQueue[str] = SimpleQueue()
    ready = Event()
    scheduler = desktop.scheduler

    def dispatch() -> None:
        nonlocal timer
        while True:
            try:
                action = commands.get_nowait()
            except Empty:
                break
            if action == "exit":
                desktop.request_exit()
                return
            if action == "settings" or not scheduler.set_paused(action == "pause"):
                desktop.open_settings()
        timer = desktop.root.after(150, dispatch)

    menu = Menu(
        MenuItem("打开练习设置", lambda: commands.put("settings"), default=True),
        Menu.SEPARATOR,
        MenuItem("暂停提醒", lambda: commands.put("pause")),
        MenuItem("继续提醒", lambda: commands.put("resume")),
        Menu.SEPARATOR,
        MenuItem("退出 PopQuiz", lambda: commands.put("exit")),
    )

    def show(icon: Icon) -> None:
        try:
            icon.visible = True
        finally:
            ready.set()

    with Image.open(ICON_PATH) as image:
        icon = Icon("PopQuiz", image.copy(), "PopQuiz", menu)
    icon.run_detached(setup=show)
    timer = desktop.root.after(150, dispatch)
    try:
        yield
    finally:
        desktop.root.after_cancel(timer)
        ready.wait(timeout=3)
        icon.stop()
