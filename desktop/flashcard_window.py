"""知识卡作答区，复用练习弹窗的标题、收藏与生命周期。"""

import tkinter as tk

from .practice_window import PracticeWindow
from .widgets import BG, MUTED, REF_BG, make_button, make_text_card


class FlashcardWindow(PracticeWindow):
    def __init__(self, *args, on_recall, **kwargs) -> None:
        self.on_recall = on_recall
        self._flipped = False
        super().__init__(*args, **kwargs)

    def _build_answer_phase(self) -> tk.Frame:
        frame = tk.Frame(self.body, bg=BG)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.back, self.back_text = make_text_card(frame, family=self.family, height=6, bg=REF_BG)
        self.back.grid(row=0, column=0, sticky="nsew")
        self.back.grid_remove()

        vocabulary = self.question.card_type == "vocabulary"
        self.cover = None
        if vocabulary:
            self.cover = tk.Label(frame, text="释义已隐藏", font=(self.family, 12), fg=MUTED, bg=REF_BG)
            self.cover.grid(row=0, column=0, sticky="nsew")

        footer = tk.Frame(frame, bg=BG)
        footer.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.flip_button = make_button(footer, "查看释义" if vocabulary else "查看答案", self._flip, family=self.family)
        self.flip_button.pack(side="left")
        self.recall_buttons = tk.Frame(footer, bg=BG)
        self.recalled_button = make_button(
            self.recall_buttons, "记住了", lambda: self._mark("记住了"), family=self.family,
        )
        self.recalled_button.pack(side="left")
        self.revisit_button = make_button(
            self.recall_buttons, "需复习", lambda: self._mark("需复习"), family=self.family, primary=False,
        )
        self.revisit_button.pack(side="left", padx=(8, 0))
        make_button(footer, "跳过", self._on_skip, family=self.family, primary=False).pack(side="right")
        return frame

    def _build_result_phase(self, *, last_question: bool) -> tk.Frame:
        return tk.Frame(self.body, bg=BG)

    def _focus_answer(self) -> None:
        (self.recalled_button if self._flipped else self.flip_button).focus_set()

    def _flip(self) -> None:
        if self._flipped:
            return
        self._flipped = True
        if self.cover is not None:
            self.cover.grid_remove()
        self._fill_text(self.back_text, self._with_sources(self.question.reference))
        self.back.grid()
        self.flip_button.pack_forget()
        self.recall_buttons.pack(side="left")
        self._focus_answer()

    def _mark(self, value: str) -> None:
        if not self._closed and self._flipped:
            self.on_recall(value)
            self._result = "submitted"
            self.close()
