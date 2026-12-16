"""共享 Tkinter 控件、配色与窗口定位。"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

BG = "#F4F6FB"
CARD = "#FFFFFF"
INK = "#161B26"
SUB = "#3C4557"
MUTED = "#6A7385"
BORDER = "#DCE2EE"
PRIMARY = "#2E5BFF"
PRIMARY_HOVER = "#1F47D6"
PRIMARY_DISABLED = "#AEBDEB"
GHOST = "#EDF1F9"
GHOST_HOVER = "#E1E8F6"
DANGER = "#D2453C"
OK_GREEN = "#1B7F4B"
REF_BG = "#F5F8FF"
TRACK = "#E7ECF7"


def pick_ui_font(root: tk.Misc) -> str:
    """挑一个系统里存在的中文友好字体。"""
    try:
        available = set(tkfont.families(root))
    except tk.TclError:
        available = set()
    for name in (
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "Segoe UI",
        "Noto Sans CJK SC",
        "PingFang SC",
    ):
        if name in available:
            return name
    return tkfont.nametofont("TkDefaultFont").actual("family")


def center_over(win: tk.Misc, master: tk.Misc | None, width: int, height: int) -> None:
    """把窗口摆到父窗口中间（没有父窗口就摆到屏幕偏上居中）。"""
    if master is not None and master.winfo_viewable():
        x = master.winfo_rootx() + (master.winfo_width() - width) // 2
        y = master.winfo_rooty() + (master.winfo_height() - height) // 3
    else:
        x = (win.winfo_screenwidth() - width) // 2
        y = (win.winfo_screenheight() - height) // 3
    x = max(0, min(x, win.winfo_screenwidth() - width))
    y = max(0, min(y, win.winfo_screenheight() - height))
    win.geometry(f"{width}x{height}+{x}+{y}")


def make_button(
    master: tk.Misc,
    text: str,
    command,
    *,
    family: str,
    primary: bool = True,
    padx: int = 22,
    pady: int = 9,
    font_size: int = 11,
) -> tk.Button:
    bg = PRIMARY if primary else GHOST
    fg = "#FFFFFF" if primary else INK
    hover = PRIMARY_HOVER if primary else GHOST_HOVER
    btn = tk.Button(
        master,
        text=text,
        command=command,
        font=(family, font_size, "bold"),
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        relief="flat",
        bd=0,
        padx=padx,
        pady=pady,
        cursor="hand2",
        highlightthickness=0,
        takefocus=True,
    )

    def on_enter(_event):
        if btn["state"] == tk.NORMAL:
            btn.configure(bg=hover)

    def on_leave(_event):
        if btn["state"] == tk.NORMAL:
            btn.configure(bg=bg)

    btn.bind("<Enter>", on_enter)
    btn.bind("<Leave>", on_leave)
    return btn


def make_text_card(
    master: tk.Misc,
    *,
    family: str,
    height: int,
    readonly: bool = True,
    bg: str = CARD,
) -> tuple[tk.Frame, tk.Text]:
    """带滚动条的多行文本框，返回 (外框, Text)。"""
    card = tk.Frame(master, bg=bg, highlightthickness=1, highlightbackground=BORDER)
    card.rowconfigure(0, weight=1)
    card.columnconfigure(0, weight=1)

    text = tk.Text(
        card,
        height=height,
        wrap="word",
        relief="flat",
        bd=0,
        bg=bg,
        fg=SUB,
        font=(family, 11),
        padx=14,
        pady=12,
        insertbackground=INK,
        selectbackground="#CFE0FF",
        undo=not readonly,
        spacing1=2,
        spacing3=4,
    )
    text.grid(row=0, column=0, sticky="nsew")

    scroll = tk.Scrollbar(card, command=text.yview, relief="flat", bd=0, width=12)
    scroll.grid(row=0, column=1, sticky="ns")
    text.configure(yscrollcommand=scroll.set)

    if readonly:
        text.configure(state=tk.DISABLED)
    return card, text
