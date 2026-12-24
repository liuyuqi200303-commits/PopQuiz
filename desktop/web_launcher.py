"""双击启动网页设置和后台练习。"""

from pathlib import Path
from functools import partial
import sys
import threading
import sqlite3
import tkinter as tk
from tkinter import messagebox
import webbrowser

import httpx

from backend.app.db.history import HistoryStore
from backend.app.db.flashcards import FlashcardStore
from backend.app.db.notes import NoteStore
from backend.app.db.favorites import FavoriteStore
from backend.app.db.settings import SettingsStore
from backend.app.integrations.bailian import BailianReviewer, build_reviewer
from backend.app.integrations.embeddings import BailianEmbedder
from backend.app.services.practice import PracticeService
from backend.app.services.favorites import FavoriteService
from backend.app.services.scheduler import PracticeScheduler

from .background import BackgroundPractice
from .launcher import enable_dpi_awareness
from .local_server import local_api
from .model_key import LocalModelKey
from .tray import system_tray
from .windows_exit import watch_uninstall

ROOT = Path(__file__).resolve().parents[1]
WEB_PORT = 8765
BASE_URL = f"http://127.0.0.1:{WEB_PORT}"


def _already_running() -> bool:
    try:
        response = httpx.get(f"{BASE_URL}/v1/settings", timeout=1, trust_env=False)
        payload = response.json()
    except (httpx.RequestError, ValueError):
        return False
    return response.is_success and isinstance(payload, dict) and {"settings", "phase", "queued"} <= payload.keys()


def main() -> None:
    if _already_running():
        webbrowser.open(BASE_URL)
        return

    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    web_root = ROOT / "frontend" / "dist"
    try:
        if not (web_root / "index.html").is_file():
            raise RuntimeError("网页还没有构建。请按 README 在 frontend 目录运行 npm run build。")
        home = Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
        data = home / ".data"
        keys = None
        if sys.platform == "win32":
            keys = LocalModelKey(BailianReviewer().base_url, data)
            model = BailianReviewer(api_key=keys.read())
        else:
            model = build_reviewer()
        store = SettingsStore(data / "settings.sqlite3")
        history = HistoryStore(data / "history.sqlite3")
        notes = NoteStore(data / "notes.sqlite3")
        cards = FlashcardStore(data / "flashcards.sqlite3")
        favorites = FavoriteService(
            FavoriteStore(data / "favorites.sqlite3"),
            data / "favorite-checkpoints.sqlite3",
        )
        embedder = BailianEmbedder(model.api_key, model.base_url) if isinstance(model, BailianReviewer) and model.api_key else None
        practice = PracticeService(model, history, notes, embedder, cards=cards)
        scheduler = PracticeScheduler(store, practice.generate_for_settings, history=history)
        exit_requested = threading.Event()
        with local_api(
            model, port=WEB_PORT, scheduler=scheduler, web_root=web_root,
            request_exit=exit_requested.set, history=history, favorites=favorites, notes=notes, cards=cards,
            practice_service=practice,
            save_model_key=partial(keys.update, practice=practice, scheduler=scheduler) if keys else None,
        ) as backend:
            desktop = BackgroundPractice(root, scheduler, backend, exit_requested, history, favorites, practice)
            with system_tray(desktop):
                watch_uninstall(root, desktop.request_exit)
                root.after(0, desktop.poll)
                root.after(0, desktop.open_settings)
                root.mainloop()
    except OSError as exc:
        if _already_running():
            webbrowser.open(BASE_URL)
        else:
            messagebox.showerror("PopQuiz 启动失败", str(exc), parent=root)
    except RuntimeError as exc:
        messagebox.showerror("PopQuiz 启动失败", str(exc), parent=root)
    except sqlite3.Error:
        messagebox.showerror("PopQuiz 启动失败", "无法打开本机数据目录中的数据库。", parent=root)
    finally:
        root.destroy()
