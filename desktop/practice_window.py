"""单题作答、反馈、重试和弹窗生命周期。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from backend.app.api.schemas import CodeFeedbackRequest
from backend.app.domain.choices import ChoiceQuestion, parse_choice_question
from backend.app.domain.code_bank import CODE_EXERCISES, CodeExercise
from backend.app.domain.fill_blanks import split_fill_blanks
from backend.app.domain.models import Question, ReviewResult
from backend.app.services.code_judge import JudgeResult

from .code_practice import CodeJudgeJob, code_prompt, present_code_result
from .review_worker import ReviewOutcome
from .reminder_window import place_bottom_right, set_no_activation
from .widgets import (
    BG,
    INK,
    SUB,
    MUTED,
    BORDER,
    PRIMARY,
    DANGER,
    OK_GREEN,
    REF_BG,
    center_over,
    make_button,
    make_text_card,
)


class PracticeWindow(tk.Toplevel):
    """一次练习：作答 -> 提交 -> 点评中 -> 点评结果 / 失败重试。"""

    def __init__(
        self,
        master: tk.Misc,
        *,
        question: Question,
        family: str,
        order: int,
        total: int | None,
        source: str,
        on_close,
        on_review_request,
        automatic: bool = False,
        verify_reference: bool = False,
        rubric_review: bool = False,
        on_favorite=None,
        read_favorite=None,
        on_code_submit=None,
        code_exercise: CodeExercise | None = None,
        on_code_review=None,
        on_exit_program=None,
        on_open_settings=None,
    ) -> None:
        super().__init__(master)
        if automatic:
            self.withdraw()
        self.question = question
        self.code_exercise = code_exercise or CODE_EXERCISES.get(question.code_id)
        self.on_code_submit = on_code_submit
        self.on_code_review = on_code_review
        self.on_exit_program = on_exit_program
        self.on_open_settings = on_open_settings
        self._code_feedback: CodeFeedbackRequest | None = None
        self._code_job: CodeJudgeJob | None = None
        self.choice = parse_choice_question(question.prompt, title=question.title)
        self.fill_segments = () if self.choice else split_fill_blanks(question.prompt, title=question.title)
        self.answer: tk.Text | None = None
        self.prompt_card: tk.Frame | None = None
        self.choice_buttons: list[tk.Radiobutton | tk.Checkbutton] = []
        self.fill_entries: list[ttk.Entry] = []
        self.single_selection: tk.StringVar | None = None
        self.multi_selection: dict[str, tk.BooleanVar] = {}
        self.family = family
        self.verify_reference = verify_reference
        self.rubric_review = rubric_review
        self.on_close = on_close
        self.on_review_request = on_review_request  # (question, answer) -> request_id
        self.on_favorite = on_favorite
        self.read_favorite = read_favorite
        self.favorite_button: tk.Button | None = None
        self._closed = False
        self._phase = "answer"  # answer | result
        self._result = "dismissed"  # dismissed | submitted | skipped
        self._answer_text = ""
        self._request_token = 0  # 当前窗口认可的点评请求号
        self._review_pending = False
        self._review_failed = False
        self._dots_job: str | None = None
        self._jobs: set[str] = set()  # 所有待执行的 after，关闭时统一取消
        self._dots = 0

        self.title("PopQuiz · 练习")
        self.configure(bg=BG)
        self.protocol("WM_DELETE_WINDOW", self.close)

        self._build(order, total, source)
        self.bind("<Escape>", self._on_escape)
        if self.read_favorite is not None:
            self.bind("<FocusIn>", self._refresh_favorite, add="+")
        if automatic:
            width = min(640, self.winfo_screenwidth() - 32)
            height = min(565, self.winfo_screenheight() - 100)
            self.minsize(min(520, width), min(470, height))
            place_bottom_right(self, width, height)
            self.attributes("-topmost", True)
            self.bind("<ButtonPress-1>", lambda _event: self._drop_topmost(), add="+")
            self.update_idletasks()
            set_no_activation(self, True)
            self.deiconify()
            self._schedule(150, lambda: set_no_activation(self, False))
        else:
            width = min(900, self.winfo_screenwidth() - 80)
            height = min(760, self.winfo_screenheight() - 80)
            center_over(self, master, width, height)
            self.minsize(700, 560)
            self._schedule(60, self._present)

    def _schedule(self, delay_ms: int, func) -> str:
        """登记 after job，close 时统一取消，避免销毁后回调报错。"""
        job = self.after(delay_ms, func)
        self._jobs.add(job)
        return job

    # ------------------------------------------------------------ 构建界面

    def _build(self, order: int, total: int | None, source: str) -> None:
        inline = bool(self.choice or self.fill_segments)
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=24, pady=(12, 4) if inline else (18, 10))

        progress = f"第 {order} 题 / 共 {total} 题" if total is not None else f"第 {order} 题"
        details = [progress, source]
        if self.question.difficulty:
            details.extend((self.question.difficulty, " / ".join(self.question.tags)))
        self.kicker_var = tk.StringVar(value=" · ".join(details))
        kicker_row = tk.Frame(head, bg=BG)
        kicker_row.pack(fill="x")
        if self.on_favorite is not None:
            self.favorite_button = tk.Button(
                kicker_row, bg=BG, activebackground="#EBEFF8", relief=tk.FLAT,
                overrelief=tk.FLAT, borderwidth=0, highlightthickness=0,
                font=("Segoe UI Symbol", 15), width=2, padx=5, pady=2, cursor="hand2",
                command=lambda: self.set_favorite(self.on_favorite()),
            )
            self.favorite_button.pack(side="right", padx=(8, 0))
            self.favorite_button.bind("<FocusIn>", lambda _event: self.favorite_button.configure(bg="#EBEFF8"))
            self.favorite_button.bind("<FocusOut>", lambda _event: self.favorite_button.configure(bg=BG))
            self.set_favorite(False)
        if self.question.sources:
            make_button(
                kicker_row, "出处",
                lambda: messagebox.showinfo("出题资料", "\n".join(self.question.sources), parent=self),
                family=self.family, primary=False, padx=8, pady=3, font_size=9,
            ).pack(side="right", padx=(8, 0))
        kicker = tk.Label(
            kicker_row,
            textvariable=self.kicker_var,
            bg=BG,
            fg=MUTED,
            font=(self.family, 9, "bold"),
            anchor="w",
            justify="left",
            wraplength=640,
        )
        kicker.pack(side="left", fill="x", expand=True)
        reserve = 52 if self.favorite_button is not None else 2
        self._bind_wraplength(kicker, kicker_row, reserve=reserve + (64 if self.question.sources else 0))

        title = tk.Label(
            head,
            text=self.question.title,
            bg=BG,
            fg=INK,
            font=(self.family, 15, "bold"),
            anchor="w",
            justify="left",
            wraplength=640,
        )
        title.pack(fill="x", pady=(4, 4) if inline else (6, 6))
        self._bind_wraplength(title, head, reserve=2)

        if not inline and not self.code_exercise and self.question.card_type != "vocabulary":
            self.prompt_card, prompt_text = make_text_card(head, family=self.family, height=4)
            self.prompt_card.pack(fill="x")
            self._fill_text(prompt_text, self._prompt())

        has_footer = self.on_open_settings is not None or self.on_exit_program is not None
        if has_footer:
            footer = tk.Frame(self, bg=BG)
            footer.pack(side="bottom", fill="x", padx=24, pady=(2, 12))
        if self.on_open_settings is not None:
            self.open_settings_button = make_button(
                footer, "打开设置", self._open_settings, family=self.family,
                primary=False, font_size=9, padx=10, pady=4,
            )
            self.open_settings_button.pack(side="left")
        if self.on_exit_program is not None:
            self.exit_program_button = make_button(
                footer, "退出程序", self._confirm_exit_program, family=self.family,
                primary=False, font_size=9, padx=10, pady=4,
            )
            self.exit_program_button.pack(side="right")

        # 两个阶段共用同一个格子，谁显示谁占满
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True, padx=24, pady=(0, 6 if has_footer else 16))
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)

        self.answer_phase = self._build_answer_phase()
        self.result_phase = self._build_result_phase(last_question=order == total)
        self.answer_phase.grid(row=0, column=0, sticky="nsew")
        self.result_phase.grid(row=0, column=0, sticky="nsew")
        self.result_phase.grid_remove()

    def set_favorite(self, saved: bool) -> None:
        if self.favorite_button is not None:
            color = "#BC8B24" if saved else "#7D8AA0"
            self.favorite_button.configure(text="★" if saved else "☆", fg=color, activeforeground=color)

    def _refresh_favorite(self, _event) -> None:
        if self.read_favorite is not None:
            self.set_favorite(self.read_favorite())

    def _build_answer_phase(self) -> tk.Frame:
        frame = tk.Frame(self.body, bg=BG)
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)
        answer_area = frame
        if self.code_exercise:
            self.editor_split = tk.PanedWindow(
                frame, orient=tk.VERTICAL, bg=BG, sashwidth=10, sashpad=1,
                showhandle=True, sashrelief=tk.FLAT, sashcursor="sb_v_double_arrow",
            )
            self.editor_split.grid(row=1, column=0, sticky="nsew")
            self.prompt_card, prompt_text = make_text_card(self.editor_split, family=self.family, height=4)
            self._fill_text(prompt_text, self._prompt())
            answer_area = tk.Frame(self.editor_split, bg=BG)
            answer_area.columnconfigure(0, weight=1)
            answer_area.rowconfigure(1, weight=1)
            self.editor_split.add(self.prompt_card, minsize=55, stretch="never")
            self.editor_split.add(answer_area, minsize=75, stretch="always")

        if self.choice:
            card = self._build_choices(frame, self.choice)
        elif self.fill_segments:
            card = self._build_fill_blanks(frame)
        else:
            bar = tk.Frame(frame, bg=BG)
            bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
            heading = "Python 编辑器" if self.code_exercise else "你的回答"
            tk.Label(bar, text=heading, bg=BG, fg=INK, font=(self.family, 11, "bold")).pack(side="left")
            self.count_var = tk.StringVar(value="0 字 · Ctrl+Enter 提交")
            if self.code_exercise:
                make_button(bar, "展开编辑器", self._expand_editor, family=self.family, primary=False,
                            font_size=9, padx=8, pady=2).pack(side="right")
            else:
                tk.Label(bar, textvariable=self.count_var, bg=BG, fg=MUTED, font=(self.family, 9)).pack(side="right")
            card, self.answer = make_text_card(
                answer_area, family="Consolas" if self.code_exercise else self.family, height=9, readonly=False,
            )
            if self.code_exercise:
                self.answer.configure(wrap="none")
                scroll = tk.Scrollbar(card, orient="horizontal", command=self.answer.xview)
                scroll.grid(row=1, column=0, sticky="ew")
                self.answer.configure(xscrollcommand=scroll.set)
                self.answer.insert("1.0", self.code_exercise.starter)
                self.answer.bind("<Tab>", self._indent_code)
            self.answer.bind("<KeyRelease>", self._on_answer_changed)
            self.answer.bind("<Control-Return>", self._on_submit_key)
            self.answer.bind("<FocusIn>", lambda _e: card.configure(highlightbackground=PRIMARY))
            self.answer.bind("<FocusOut>", lambda _e: card.configure(highlightbackground=BORDER))
        self.answer_card = card
        self.answer_card.grid(row=1, column=0, sticky="nsew")
        self._focus_answer()

        self.preview_card = tk.Frame(answer_area, bg=BG)
        self.preview_card.grid(row=1, column=0, sticky="nsew")
        self.preview_card.grid_remove()
        self.preview_card.columnconfigure(0, weight=1)
        self.preview_card.rowconfigure(1, weight=1)
        if self.verify_reference:
            label = "出题时的候选答案（待核验）"
        else:
            label = "示例答案" if self.rubric_review else "参考答案"
        self.preview_label = tk.Label(self.preview_card, text=label, bg=BG, fg=MUTED, font=(self.family, 9))
        self.preview_label.grid(row=0, column=0, sticky="w")
        self.preview_label_text = label
        preview, self.preview_text = make_text_card(
            self.preview_card, family="Consolas" if self.code_exercise else self.family, height=3, bg=REF_BG,
        )
        preview.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        self._fill_text(self.preview_text, self._answer_with_context(self.question.reference))

        footer = tk.Frame(frame, bg=BG)
        footer.grid(row=2, column=0, sticky="ew", pady=(9, 0))
        self.submit_button = make_button(
            footer, "提交", self._on_submit, family=self.family
        )
        self.submit_button.pack(side="left")
        if self.code_exercise:
            self.run_button = make_button(
                footer, "运行示例", self._run_code_example, family=self.family, primary=False, padx=12,
            )
            self.run_button.pack(side="left", padx=(8, 0))
        make_button(
            footer, "跳过", self._on_skip, family=self.family, primary=False, padx=12,
        ).pack(side="left", padx=(10, 0))
        self.preview_button = make_button(
            footer, "查看答案", self._toggle_preview, family=self.family, primary=False, padx=12,
        )
        self.preview_button.pack(side="left", padx=(10, 0))
        self.hint_var = tk.StringVar(value="")
        self.hint_label = tk.Label(
            frame,
            textvariable=self.hint_var,
            bg=BG,
            fg=DANGER,
            font=(self.family, 9),
            anchor="w",
        )
        self.hint_label.grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.hint_label.grid_remove()
        return frame

    def _prompt(self) -> str:
        if self.code_exercise is None:
            return self.question.prompt
        return code_prompt(self.question.prompt, self.code_exercise)

    def _expand_editor(self) -> None:
        width = min(920, self.winfo_screenwidth() - 40)
        height = min(730, self.winfo_screenheight() - 100)
        place_bottom_right(self, width, height)
        self._focus_answer()

    def _indent_code(self, _event=None) -> str:
        if self.answer is not None:
            self.answer.insert("insert", "    ")
        return "break"

    @property
    def _code_pending(self) -> bool:
        return self._code_job is not None

    def _run_code_example(self) -> None:
        self._start_code_job(submit=False)

    def _start_code_job(self, *, submit: bool) -> None:
        exercise = self.code_exercise
        if self._code_pending or self._closed or exercise is None:
            return
        source = self.get_answer()
        if not source:
            self.hint_var.set("请先补充函数实现。")
            self.hint_label.grid()
            return
        job = CodeJudgeJob(exercise, source, submit=submit)
        self._code_job = job
        self._on_answer_changed()
        self.hint_var.set("正在隔离运行…")
        self.hint_label.grid()
        for widget in (self.answer, self.submit_button, self.run_button):
            widget.configure(state=tk.DISABLED)

        def poll() -> None:
            result = job.take_result()
            if result is None:
                self._schedule(80, poll)
                return
            self._code_job = None
            self._on_answer_changed()
            for widget in (self.answer, self.submit_button, self.run_button):
                widget.configure(state=tk.NORMAL)
            self._show_code_result(source, result, submit=submit)

        self._schedule(80, poll)

    def _show_code_result(self, source: str, result: JudgeResult, *, submit: bool) -> None:
        view = present_code_result(f"{self.question.prompt}\n{self.code_exercise.signature}", source, result, submit=submit)
        if view.feedback is not None:
            self._phase = "result"
            self._result = "submitted"
            self._show_reference(source)
            if self.on_code_submit is not None:
                self.on_code_submit(source, view.verdict)
            self.review_status_var.set(view.verdict)
            self._set_review_body([(view.text, "body")])
            self._code_feedback = view.feedback
            return
        self.preview_label.configure(text="判题结果")
        self._fill_text(self.preview_text, view.text)
        self.answer_card.grid_remove()
        self.preview_card.grid()
        self.preview_button.configure(text="返回编辑")

    def _build_choices(self, master: tk.Misc, choice: ChoiceQuestion) -> tk.Frame:
        card, content = make_text_card(master, family=self.family, height=7)
        content.configure(state=tk.NORMAL, takefocus=False, pady=8, spacing1=0, spacing3=2)
        content.insert("end", choice.stem + "\n")
        if not choice.multiple:
            self.single_selection = tk.StringVar(master=self, value="")
        background = content.cget("bg")
        for key, label in choice.options:
            style = {
                "text": f"{key}. {label}", "bg": background, "activebackground": background,
                "fg": INK, "font": (self.family, 11), "anchor": "w", "justify": "left",
                "pady": 0, "borderwidth": 0, "highlightthickness": 1,
                "command": self._on_answer_changed, "wraplength": 430,
            }
            if choice.multiple:
                variable = tk.BooleanVar(master=self, value=False)
                self.multi_selection[key] = variable
                button = tk.Checkbutton(content, variable=variable, **style)
            else:
                button = tk.Radiobutton(content, variable=self.single_selection, value=key, **style)
            button.bind("<Control-Return>", self._on_submit_key)
            self._bind_wraplength(button, content, reserve=52)
            self.choice_buttons.append(button)
            content.window_create("end", window=button)
            content.insert("end", "\n")
        content.configure(state=tk.DISABLED)
        return card

    def _build_fill_blanks(self, master: tk.Misc) -> tk.Frame:
        card, content = make_text_card(master, family=self.family, height=7)
        content.configure(state=tk.NORMAL, takefocus=False)
        content.insert("end", self.fill_segments[0])
        for suffix in self.fill_segments[1:]:
            entry = ttk.Entry(content, width=13, font=(self.family, 11))
            entry.bind("<Control-Return>", self._on_submit_key)
            entry.bind("<KeyRelease>", self._on_answer_changed)
            self.fill_entries.append(entry)
            content.window_create("end", window=entry, padx=4, pady=3)
            content.insert("end", suffix)
        content.configure(state=tk.DISABLED)
        return card

    def _toggle_preview(self) -> None:
        if self.preview_card.winfo_manager():
            self.preview_card.grid_remove()
            self.answer_card.grid()
            self.preview_button.configure(text="查看答案")
        else:
            self.preview_label.configure(text=self.preview_label_text)
            self._fill_text(self.preview_text, self._answer_with_context(self.question.reference))
            self.answer_card.grid_remove()
            self.preview_card.grid()
            self.preview_button.configure(text="收起答案")

    def _build_result_phase(self, *, last_question: bool) -> tk.Frame:
        frame = tk.Frame(self.body, bg=BG)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        # --- 点评标题行
        review_head = tk.Frame(frame, bg=BG)
        review_head.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.review_status_var = tk.StringVar(value="")
        tk.Label(
            review_head,
            textvariable=self.review_status_var,
            bg=BG,
            fg=MUTED,
            font=(self.family, 9),
        ).pack(side="left")
        self.retry_button = make_button(
            review_head,
            "重试",
            self._on_retry,
            family=self.family,
            primary=False,
            padx=12,
            pady=4,
            font_size=9,
        )  # 失败时才 pack

        self.result_tabs = ttk.Notebook(frame)
        self.result_tabs.grid(row=1, column=0, sticky="nsew")
        self.result_tabs.enable_traversal()

        review_card, self.review_text = make_text_card(
            self.result_tabs, family=self.family, height=7,
        )
        self.result_tabs.add(review_card, text="判题结果" if self.code_exercise else "AI 点评")
        self._configure_review_tags()

        answer_font = "Consolas" if self.code_exercise else self.family
        ref_card, self.ref_text = make_text_card(self.result_tabs, family=answer_font, height=7, bg=REF_BG)
        self.result_tabs.add(ref_card, text="示例答案" if self.rubric_review else "参考答案")

        mine_card, self.mine_text = make_text_card(self.result_tabs, family=answer_font, height=7)
        self.result_tabs.add(mine_card, text="我的回答")

        question_card, question_text = make_text_card(
            self.result_tabs, family=self.family, height=7,
        )
        self.result_tabs.add(question_card, text="题目")
        self._fill_text(question_text, self._with_sources(self._prompt()))

        footer = tk.Frame(frame, bg=BG)
        footer.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.close_button = make_button(
            footer, "关闭", self.close, family=self.family
        )
        self.close_button.pack(side="left")
        if self.code_exercise:
            self.continue_editing_button = make_button(
                footer, "继续编辑", self._continue_code_editing, family=self.family, primary=False,
            )
            self.continue_editing_button.pack(side="left", padx=(8, 0))
        if self.code_exercise and self.on_code_review is not None:
            self.code_review_button = make_button(
                footer, "AI 代码点评", self._start_code_review, family=self.family, primary=False,
            )
            self.code_review_button.pack(side="left", padx=(8, 0))
        if last_question:
            tk.Label(
                footer, text="关闭后结束本轮练习", bg=BG, fg=MUTED,
                font=(self.family, 9),
            ).pack(side="left", padx=(14, 0))
        return frame

    def _continue_code_editing(self) -> None:
        if self._closed or self._phase != "result":
            return
        self._phase = "answer"
        self._review_pending = False
        self._request_token = 0  # 之前提交的晚到点评只保存到历史。
        self._code_feedback = None
        if hasattr(self, "code_review_panel") and str(self.code_review_panel) in self.result_tabs.tabs():
            self.result_tabs.hide(self.code_review_panel)
        if self.on_code_review is not None:
            self.code_review_button.configure(text="AI 代码点评", state=tk.NORMAL)
        self.kicker_var.set(self.kicker_var.get().removesuffix(" · 已作答"))
        self.result_phase.grid_remove()
        if self.preview_card.winfo_manager():
            self._toggle_preview()
        self.submit_button.configure(text="重新提交")
        self.answer_phase.grid()
        self._focus_answer()

    def _configure_review_tags(self) -> None:
        text = self.review_text
        text.configure(state=tk.NORMAL)
        text.delete("1.0", "end")
        text.tag_configure(
            "heading", font=(self.family, 10, "bold"), foreground=INK, spacing3=2
        )
        text.tag_configure("ok", foreground=OK_GREEN, font=(self.family, 11, "bold"))
        text.tag_configure("plus", foreground=PRIMARY, font=(self.family, 11, "bold"))
        text.tag_configure("body", foreground=SUB, lmargin2=22, spacing3=6)
        text.tag_configure("muted", foreground=MUTED, spacing3=6)
        text.tag_configure("err", foreground=DANGER, spacing3=6)
        text.configure(state=tk.DISABLED)

    def _bind_wraplength(
        self, label: tk.Label | tk.Radiobutton | tk.Checkbutton, container: tk.Misc, reserve: int,
    ) -> None:
        state = {"width": 0}

        def on_configure(event):
            if event.width == state["width"]:
                return
            state["width"] = event.width
            label.configure(wraplength=max(240, event.width - reserve))

        container.bind("<Configure>", on_configure, add="+")

    # ------------------------------------------------------------ 阶段切换

    def reveal(self) -> None:
        set_no_activation(self, False)
        self.deiconify()
        self._present()

    def _present(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self.attributes("-topmost", True)
            self.lift()
            self.focus_force()
            self._schedule(450, self._drop_topmost)
        except tk.TclError:
            pass
        if self._phase == "answer":
            self._schedule(120, self._focus_answer)

    def _focus_answer(self) -> None:
        try:
            if self.winfo_exists() and self._phase == "answer":
                if self.fill_entries:
                    target = self.fill_entries[0]
                elif self.choice_buttons:
                    target = self.choice_buttons[0]
                else:
                    target = self.answer
                target.focus_set()
        except tk.TclError:
            pass

    def _drop_topmost(self) -> None:
        try:
            if self.winfo_exists():
                self.attributes("-topmost", False)
        except tk.TclError:
            pass

    def get_answer(self) -> str:
        if self.answer is not None:
            text = self.answer.get("1.0", "end-1c")
            if self.code_exercise:
                code = text.rstrip()
                return "" if code == self.code_exercise.starter.rstrip() else code
            return text.strip()
        if self.single_selection is not None:
            return self.single_selection.get()
        if self.fill_entries:
            values = [entry.get().strip() for entry in self.fill_entries]
            if len(values) == 1:
                return values[0]
            if any(values):
                return "\n".join(f"第 {index} 空：{value or '未填写'}" for index, value in enumerate(values, start=1))
        return ", ".join(key for key, value in self.multi_selection.items() if value.get())

    def _on_answer_changed(self, _event=None) -> None:
        if self.answer is not None:
            self.count_var.set(f"{len(self.get_answer())} 字 · Ctrl+Enter 提交")
        if self.hint_var.get():
            self.hint_var.set("")
            self.hint_label.grid_remove()

    def _on_submit_key(self, _event=None):
        self._on_submit()
        return "break"

    def _on_submit(self) -> None:
        """重复提交的第一道闸：阶段不是 answer 就直接忽略。"""
        if self._phase != "answer" or self._closed:
            return
        if self.code_exercise:
            self._start_code_job(submit=True)
            return
        text = self.get_answer()
        if not text:
            if self.choice:
                hint = "请先选择选项。"
            elif self.fill_segments:
                hint = "请先填写空格。"
            elif self.code_exercise:
                hint = "请先补充函数实现。"
            else:
                hint = "还没写内容：先写几句思路，或者点「跳过」"
            self.hint_var.set(hint)
            self.hint_label.grid()
            if self.preview_card.winfo_manager():
                self._toggle_preview()
            self._focus_answer()
            return

        self._phase = "result"
        self._result = "submitted"
        self._answer_text = text
        self.submit_button.configure(state=tk.DISABLED)

        self._show_reference(text)
        self._start_review()

    @staticmethod
    def _fill_text(widget: tk.Text, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state=tk.DISABLED)
        widget.yview_moveto(0.0)

    def _show_reference(self, text: str) -> None:
        reference = (self._with_sources("参考答案尚在核验。") if self.verify_reference
                     else self._answer_with_context(self.question.reference))
        self._fill_text(self.ref_text, reference)
        self._fill_text(self.mine_text, text)
        if self.prompt_card is not None and not self.code_exercise:
            self.prompt_card.pack_forget()
        self.result_tabs.select(0)

        self.kicker_var.set(self.kicker_var.get() + " · 已作答")
        self.answer_phase.grid_remove()
        self.result_phase.grid()
        self.close_button.focus_set()

    # ------------------------------------------------------------ 点评

    def _with_sources(self, text: str) -> str:
        if not self.question.sources:
            return text
        return f"{text}\n\n出题资料\n" + "\n".join(self.question.sources)

    def _answer_with_context(self, text: str) -> str:
        if self.question.source_evidence:
            quotes = [f"{citation}\n{quote}" for citation, quote in self.question.source_evidence]
            text = f"{text}\n\n笔记原文依据\n" + "\n\n".join(quotes)
        else:
            text = self._with_sources(text)
        if self.question.reference_extension:
            text += f"\n\n模型补充说明（不参与判分）\n{self.question.reference_extension}"
        return text

    def _start_review(self) -> None:
        """发起一次点评。重试也走这里，每次都是新的 request_id。"""
        if self._closed or self._review_pending:
            return
        self._review_pending = True
        self._review_failed = False
        self._request_token = self.on_review_request(self.question, self._answer_text)
        self.retry_button.pack_forget()
        self._render_pending()
        self._start_dots()

    def _start_code_review(self) -> None:
        if self._closed or self._review_pending or self._code_feedback is None:
            return
        self._review_pending = True
        self.code_review_button.configure(state=tk.DISABLED)
        if not hasattr(self, "code_review_panel"):
            self.code_review_panel, self.code_review_text = make_text_card(
                self.result_tabs, family=self.family, height=7,
            )
        self.result_tabs.add(self.code_review_panel, text="AI 代码点评")
        self.result_tabs.select(self.code_review_panel)
        self._fill_text(self.code_review_text, "正在根据代码和判题结果生成建议…")
        self._request_token = self.on_code_review(self._code_feedback)

    def _on_retry(self) -> None:
        # 只有"上一次确实失败了"才允许重试，避免成功后误触重复请求
        if self._closed or self._review_pending or not self._review_failed:
            return
        if not self._answer_text:
            return
        self._start_review()

    def _render_pending(self) -> None:
        title = "正在核验参考答案，请稍候" if self.verify_reference else "模型正在点评，请稍候"
        self._set_review_body([(title, "heading")])
        self.review_status_var.set("点评中")

    def _start_dots(self) -> None:
        self._stop_dots()
        self._dots = 0

        def tick():
            self._dots_job = None
            if self._closed or not self._review_pending:
                return
            self._dots = (self._dots + 1) % 4
            self.review_status_var.set("点评中" + "·" * self._dots)
            try:
                self._dots_job = self.after(400, tick)
            except tk.TclError:
                self._dots_job = None

        self._dots_job = self.after(400, tick)

    def _stop_dots(self) -> None:
        if self._dots_job is not None:
            try:
                self.after_cancel(self._dots_job)
            except tk.TclError:
                pass
            self._dots_job = None

    def _set_review_body(self, runs: list[tuple[str, str]]) -> None:
        text = self.review_text
        text.configure(state=tk.NORMAL)
        text.delete("1.0", "end")
        for chunk, tag in runs:
            text.insert("end", chunk, tag)
        text.configure(state=tk.DISABLED)
        text.yview_moveto(0.0)

    def receive_review(self, outcome: ReviewOutcome) -> None:
        """由 QuizApp 在 Tk 主线程调用；窗口已关或请求已过期时不会被调用。"""
        if self._closed or not self.winfo_exists():
            return
        if outcome.request_id != self._request_token:
            return  # 迟到的旧结果（例如重试后旧请求才回来）
        self._review_pending = False
        self._stop_dots()
        if self.code_exercise:
            if outcome.ok and outcome.result is not None:
                result = outcome.result
                summary = "\n".join(result.correct_points)
                suggestions = "\n\n".join(f"{number}. {point}" for number, point in enumerate(result.supplement_points, 1))
                self._fill_text(self.code_review_text, "\n\n".join(part for part in (summary, suggestions) if part))
                self._code_feedback = None
                self.code_review_button.configure(text="点评已完成")
            else:
                self._fill_text(self.code_review_text, outcome.error)
                if outcome.retryable:
                    self.code_review_button.configure(text="重试点评", state=tk.NORMAL)
            return
        if outcome.ok and outcome.result is not None:
            if outcome.result.confirmation_reason:
                self._render_confirmation(outcome.result.confirmation_reason)
            else:
                self._render_success(outcome.result)
        else:
            self._render_error(outcome.error, outcome.retryable)

    def _render_success(self, result: ReviewResult) -> None:
        if result.verified_reference:
            self._fill_text(self.ref_text, self._answer_with_context(result.verified_reference))
        if result.example_answer:
            self._fill_text(self.ref_text, self._answer_with_context(result.example_answer))
        if result.objective_verdict:
            self.result_tabs.tab(0, text="判题结果")
            label, detail = {
                "correct": ("回答正确", "你的答案与核实后的参考答案一致。"),
                "incorrect": ("回答错误", "你的答案与核实后的参考答案不一致。可查看「参考答案」了解解析。"),
                "unrecognized": ("未能识别作答", "系统无法读取你的答案格式。可查看「参考答案」了解作答格式。"),
            }[result.objective_verdict]
            self._set_review_body([(label + "\n", "heading"), (detail, "body")])
            self.review_status_var.set(label)
            self.kicker_var.set(self.kicker_var.get().removesuffix("已作答") + label)
            self.close_button.focus_set()
            return
        runs: list[tuple[str, str]] = []

        runs.append(("答对的点\n", "heading"))
        if result.correct_points:
            for point in result.correct_points:
                runs.append(("✓  ", "ok"))
                runs.append((point + "\n", "body"))
        else:
            runs.append(("这次没有明显踩到关键点，重点看下面的补充。\n", "muted"))

        heading = "需要改进" if result.feedback_separated else "可补充的点"
        runs.append((f"\n{heading}\n", "heading"))
        if result.supplement_points:
            for point in result.supplement_points:
                runs.append(("＋  ", "plus"))
                runs.append((point + "\n", "body"))
        else:
            runs.append(("回答已经覆盖得比较完整。\n", "muted"))

        if result.extension_points:
            runs.append(("\n可选拓展\n", "heading"))
            for point in result.extension_points:
                runs.append(("·  ", "plus"))
                runs.append((point + "\n", "body"))

        if result.degraded:
            runs.append(("\n（模型未按结构化格式返回，以上为原文。）", "muted"))

        self._set_review_body(runs)
        self.review_status_var.set(
            f"完成 · 答对 {len(result.correct_points)} 条 / "
            f"{heading} {len(result.supplement_points)} 条"
        )
        self.kicker_var.set(self.kicker_var.get().removesuffix("已作答") + "已点评")
        self.close_button.focus_set()

    def _render_confirmation(self, reason: str) -> None:
        self._set_review_body([
            ("参考答案未核实\n", "heading"),
            (f"{reason}\n", "body"),
            ("可以关闭窗口，继续下一题。", "muted"),
        ])
        candidate = f"出题时的候选答案（尚未核实）\n\n{self.question.reference}"
        self._fill_text(self.ref_text, self._answer_with_context(candidate))
        self.review_status_var.set("未给出正误点评")
        self.kicker_var.set(self.kicker_var.get().removesuffix("已作答") + "参考答案未核实")

    def _render_error(self, message: str, retryable: bool) -> None:
        if self.verify_reference:
            candidate = f"出题时的候选答案（核验或点评未完成）\n\n{self.question.reference}"
            self._fill_text(self.ref_text, self._answer_with_context(candidate))
        self._set_review_body(
            [
                ("点评失败\n", "heading"),
                (message + "\n", "err"),
                (
                    "可以点右上角「重试」再请求一次；参考答案不受影响。"
                    if retryable
                    else "这个错误重试通常没用，先看上面的原因。",
                    "muted",
                ),
            ]
        )
        self.review_status_var.set("失败")
        self._review_failed = retryable
        if retryable:
            self.retry_button.pack(side="right")
        else:
            self.retry_button.pack_forget()

    # ------------------------------------------------------------ 关闭

    def _cancel_jobs(self) -> None:
        """取消所有待执行的 after，供 close() 和主窗口强制退出复用。"""
        for job in list(self._jobs):
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        self._jobs.clear()

    def _on_skip(self) -> None:
        if self._phase != "answer" or self._closed:
            return
        if self.get_answer() and not messagebox.askyesno(
            "跳过本题", "已写的内容不会保存，确定跳过？", parent=self
        ):
            return
        self._result = "skipped"
        self.close()

    def _on_escape(self, _event=None) -> None:
        if self._phase == "result":
            self.close()
        # 作答阶段按 Esc 不关闭，避免手滑丢掉已写内容

    def _open_settings(self) -> None:
        self._drop_topmost()
        self.on_open_settings()

    def _confirm_exit_program(self) -> None:
        message = "退出 PopQuiz 并停止桌面弹题？"
        if self._phase == "answer" and self.get_answer():
            message += "\n\n当前未提交的作答不会保存。"
        if messagebox.askyesno("退出程序", message, parent=self):
            self.on_exit_program()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._code_job is not None:
            self._code_job.cancel()
        self._stop_dots()
        self._cancel_jobs()
        try:
            self.destroy()
        except tk.TclError:
            pass
        self.on_close(self._result)
