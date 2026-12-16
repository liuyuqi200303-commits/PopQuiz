"""初始化 Windows DPI，启动本地服务与 Tkinter。"""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import messagebox

from .app import QuizApp
from .local_server import local_api


def enable_dpi_awareness() -> None:
    """Windows 高分屏下避免界面发虚，必须在 tk.Tk() 之前调用。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    enable_dpi_awareness()
    root = tk.Tk()
    try:
        with local_api() as backend:
            QuizApp(root, reviewer=backend)
            root.mainloop()
    except (OSError, RuntimeError) as exc:
        messagebox.showerror("PopQuiz 启动失败", str(exc), parent=root)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
