"""右下角的轻量练习提醒。"""

import sys
import tkinter as tk
from typing import Callable

from .widgets import BORDER, CARD, INK, make_button


def _work_area(window: tk.Toplevel) -> tuple[int, int, int, int]:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        area = wintypes.RECT()
        spi_getworkarea = 0x0030
        if ctypes.windll.user32.SystemParametersInfoW(spi_getworkarea, 0, ctypes.byref(area), 0):
            return area.left, area.top, area.right, area.bottom
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()


def set_no_activation(window: tk.Toplevel, enabled: bool) -> None:
    if sys.platform != "win32":
        return

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    get_ancestor = user32.GetAncestor
    get_ancestor.argtypes = [wintypes.HWND, wintypes.UINT]
    get_ancestor.restype = wintypes.HWND
    get_style = user32.GetWindowLongW
    get_style.argtypes = [wintypes.HWND, ctypes.c_int]
    get_style.restype = ctypes.c_long
    set_style = user32.SetWindowLongW
    set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    set_style.restype = ctypes.c_long

    ga_root = 2
    extended_style = -20
    no_activate = 0x08000000
    hwnd = get_ancestor(window.winfo_id(), ga_root)
    if hwnd:
        style = get_style(hwnd, extended_style)
        set_style(hwnd, extended_style, style | no_activate if enabled else style & ~no_activate)


def place_bottom_right(window: tk.Toplevel, width: int, height: int) -> None:
    left, top, right, bottom = _work_area(window)
    x, y = max(left, right - width - 16), max(top, bottom - height - 16)
    window.geometry(f"{width}x{height}{x:+d}{y:+d}")


class ReminderWindow(tk.Toplevel):
    def __init__(
        self,
        master: tk.Tk,
        *,
        title: str,
        family: str,
        on_open: Callable[[], None],
        on_later: Callable[[], None],
    ) -> None:
        super().__init__(master)
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)

        card = tk.Frame(self, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill="both", expand=True)
        tk.Label(
            card, text=title, bg=CARD, fg=INK, font=(family, 11, "bold"),
            justify="left", anchor="w", wraplength=290,
        ).pack(fill="x", padx=14, pady=(12, 8))

        actions = tk.Frame(card, bg=CARD)
        actions.pack(fill="x", padx=14, pady=(0, 12))
        self.answer_button = make_button(actions, "作答", on_open, family=family, pady=5)
        self.answer_button.pack(side="left")
        self.later_button = make_button(
            actions, "稍后", on_later, family=family, primary=False, pady=5,
        )
        self.later_button.pack(side="left", padx=(8, 0))

        self.update_idletasks()
        width, height = max(320, self.winfo_reqwidth()), self.winfo_reqheight()
        place_bottom_right(self, width, height)
        set_no_activation(self, True)
        self.deiconify()
