"""桌面主窗口、倒计时与后台请求结果分发。"""

from __future__ import annotations

import tkinter as tk

from backend.app.domain.models import GENERATED_QUESTION_COUNT, MAX_GOAL_LENGTH, Question

from .generation_worker import GenerationService
from .practice_round import PracticeRound, RoundPhase
from .practice_window import PracticeWindow
from .reminder_schedule import DEFAULT_MINUTES, MAX_INTERVAL_MINUTES, ReminderSchedule
from .reminder_window import ReminderWindow
from .review_worker import ReviewOutcome, ReviewService
from .widgets import (
    BG,
    CARD,
    INK,
    SUB,
    MUTED,
    BORDER,
    PRIMARY,
    PRIMARY_DISABLED,
    DANGER,
    TRACK,
    center_over,
    make_button,
    pick_ui_font,
)


POLL_INTERVAL_MS = 100


class QuizApp:
    def __init__(
        self, root: tk.Tk, *, reviewer, generator=None,
        poll_interval_ms: int = POLL_INTERVAL_MS,
        schedule: ReminderSchedule | None = None,
    ) -> None:
        self.root = root
        self.family = pick_ui_font(root)
        self.round = PracticeRound()
        self.schedule = schedule if schedule is not None else ReminderSchedule()
        self._tick_job: str | None = None
        self._poll_job: str | None = None
        self._closing = False
        self.practice_window: PracticeWindow | None = None
        self.reminder_window: ReminderWindow | None = None
        self.submitted = 0
        self.skipped = 0

        self.reviewer = reviewer
        self.generation = GenerationService(generator if generator is not None else reviewer)
        self.service = ReviewService(self.reviewer)
        self._review_seq = 0
        self.reviews_ok = 0
        self.reviews_failed = 0
        self.reviews_dropped = 0
        self.poll_interval_ms = poll_interval_ms

        self._build_ui()
        self._render_status()
        self._poll_job = self.root.after(self.poll_interval_ms, self._drain_results)

    # ------------------------------------------------------------ 界面

    def _build_ui(self) -> None:
        root = self.root
        root.title("PopQuiz · 桌面练习")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self._on_root_close)

        card = tk.Frame(root, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill="both", expand=True, padx=18, pady=18)

        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=26, pady=22)

        tk.Label(
            inner,
            text="PopQuiz",
            bg=CARD,
            fg=MUTED,
            font=(self.family, 9, "bold"),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            inner,
            text="最近在学什么",
            bg=CARD,
            fg=INK,
            font=(self.family, 16, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(6, 8))

        self.goal_var = tk.StringVar()
        self.goal_hint = tk.StringVar()
        self.goal_entry = tk.Entry(
            inner, textvariable=self.goal_var, font=(self.family, 11),
            fg=INK, relief="solid", bd=1,
        )
        self.goal_entry.pack(fill="x", ipady=6)
        self.goal_entry.bind("<Return>", self._start_from_entry)
        self._goal_trace = self.goal_var.trace_add("write", lambda *_: self.goal_hint.set(""))
        self.goal_entry.focus_set()

        tk.Label(
            inner, textvariable=self.goal_hint, bg=CARD, fg=DANGER,
            font=(self.family, 9), anchor="w",
        ).pack(fill="x", pady=(2, 0))

        timing = tk.Frame(inner, bg=CARD)
        timing.pack(fill="x", pady=(3, 8))
        tk.Label(timing, text="随机间隔（分钟）", bg=CARD, fg=SUB).pack(side="left")
        self.min_minutes = tk.StringVar(value=str(DEFAULT_MINUTES[0]))
        self.max_minutes = tk.StringVar(value=str(DEFAULT_MINUTES[1]))
        for text, variable in (("最短", self.min_minutes), ("最长", self.max_minutes)):
            tk.Label(timing, text=text, bg=CARD, fg=SUB).pack(side="left", padx=(8, 3))
            tk.Spinbox(
                timing, from_=1, to=MAX_INTERVAL_MINUTES, width=4, textvariable=variable,
            ).pack(side="left")
        self.pause_button = make_button(
            timing, "暂停", self._toggle_pause, family=self.family, primary=False, padx=12, pady=4,
        )
        self.pause_button.pack(side="right")

        actions = tk.Frame(inner, bg=CARD)
        actions.pack(fill="x", pady=(4, 14))
        make_button(actions, "开始练习", self._start_from_entry, family=self.family).pack(side="left")
        self.builtin_button = make_button(
            actions, "使用内置题库", self._use_builtin, family=self.family, primary=False,
        )
        self.builtin_button.pack(side="left", padx=(8, 0))

        self.ask_button = make_button(
            actions, "立即出题", self._on_ask_clicked, family=self.family
        )
        self.ask_button.pack(side="right")

        self.bar_track = tk.Frame(inner, bg=TRACK, height=6)
        self.bar_track.pack(fill="x")
        self.bar_track.pack_propagate(False)
        self.bar_fill = tk.Frame(self.bar_track, bg=PRIMARY, height=6)
        self.bar_fill.place(x=0, y=0, relheight=1.0, relwidth=1.0)

        status_row = tk.Frame(inner, bg=CARD)
        status_row.pack(fill="x", pady=(10, 0))
        self.dot = tk.Frame(status_row, bg=PRIMARY, width=6, height=6)
        self.dot.pack(side="left", pady=(0, 1))
        self.status_var = tk.StringVar(value="")
        tk.Label(
            status_row,
            textvariable=self.status_var,
            bg=CARD,
            fg=SUB,
            font=(self.family, 9),
            anchor="w",
            justify="left",
            wraplength=440,
        ).pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.retry_generation_button = make_button(
            inner, "重试出题", self._retry_generation, family=self.family, primary=False,
            padx=12, pady=4, font_size=9,
        )

        self.stats_var = tk.StringVar(value="")
        self.stats_label = tk.Label(
            inner,
            textvariable=self.stats_var,
            bg=CARD,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        )
        self.stats_label.pack(fill="x", pady=(6, 0))

        self.model_var = tk.StringVar(value="")
        tk.Label(
            inner,
            textvariable=self.model_var,
            bg=CARD,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

        self._render_stats()
        self._render_model()
        center_over(root, None, 560, 490)

    def _render_model(self) -> None:
        describe = getattr(self.reviewer, "describe", None)
        label = describe() if callable(describe) else type(self.reviewer).__name__
        self.model_var.set(f"点评：{label}")

    # ------------------------------------------------------------ 倒计时

    def _cancel_tick(self) -> None:
        if self._tick_job is not None:
            try:
                self.root.after_cancel(self._tick_job)
            except tk.TclError:
                pass
            self._tick_job = None
        self.schedule.cancel()

    def _can_countdown(self) -> bool:
        return (
            not self._closing and self.round.phase is RoundPhase.READY
            and self.practice_window is None and self.reminder_window is None
        )

    def _ensure_countdown(self) -> None:
        if self._tick_job is None and self._can_countdown():
            self.schedule.start()
            self._tick_job = self.root.after(1000, self._on_tick)
        self._render_status()

    def _on_tick(self) -> None:
        self._tick_job = None
        if not self._can_countdown():
            return
        if self.schedule.remaining == 0:
            self._show_reminder()
            return
        self._render_status()
        self._tick_job = self.root.after(1000, self._on_tick)

    def _render_status(self) -> None:
        phase = self.round.phase
        ready = self.practice_window is None and phase is RoundPhase.READY
        self._set_ask_enabled(ready)
        self.pause_button.configure(
            text="继续练习" if self.round.paused else "暂停",
            state=tk.NORMAL if self.round.can_pause else tk.DISABLED,
        )
        retry = not self.round.paused and self.round.retryable
        if retry:
            self.retry_generation_button.pack(before=self.stats_label, anchor="w", pady=(6, 0))
        else:
            self.retry_generation_button.pack_forget()

        count = "缓存待练" if self.round.goal else "剩余"
        if phase is RoundPhase.PAUSED:
            status = f"练习已暂停 · {count} {self.round.remaining} 题"
        elif self.practice_window is not None:
            status = "练习窗口已打开，先完成这一题"
        elif self.reminder_window is not None:
            status = "有一道题待作答"
        elif ready:
            minutes, seconds = divmod(self.schedule.remaining, 60)
            status = (
                f"{self.round.source} · {count} {self.round.remaining} 题"
                f" · {minutes}:{seconds:02d} 后提醒"
            )
        elif phase is RoundPhase.GENERATING:
            verb = "正在补题" if self.round.total else "正在出题"
            status = f"{verb} · {GENERATED_QUESTION_COUNT} 道 · {self.round.goal}"
        elif phase is RoundPhase.FAILED:
            status = f"出题失败 · {self.round.error[:200]}"
        elif phase is RoundPhase.FINISHED:
            status = "本轮结束。可输入学习目标开始新一轮，或使用内置题库。"
        else:
            status = "输入学习目标后开始练习，例如 LangGraph 的状态管理与持久化。"
        if phase is RoundPhase.READY:
            if self.round.generation_pending:
                status += " · 正在补题"
            elif self.round.error:
                status += f" · 补题失败（{self.round.error[:140]}）"
        self.status_var.set(status)
        self.dot.configure(bg=PRIMARY if ready else MUTED)
        ratio = self.schedule.remaining / self.schedule.duration if self.schedule.duration else 0.0
        self.bar_fill.place_configure(relwidth=max(0.0, min(1.0, ratio)))

    def _render_stats(self) -> None:
        self.stats_var.set(
            f"已提交 {self.submitted} 题 · 已跳过 {self.skipped} 题 · "
            f"点评成功 {self.reviews_ok} · 失败 {self.reviews_failed} · "
            f"丢弃旧结果 {self.reviews_dropped}"
        )

    # ------------------------------------------------------------ 出题

    def _start_from_entry(self, _event=None) -> None:
        goal = self.goal_var.get().strip()
        if not goal or len(goal) > MAX_GOAL_LENGTH:
            self.goal_hint.set(f"请输入 1 到 {MAX_GOAL_LENGTH} 字的学习目标。")
            self.goal_entry.focus_set()
            return
        if self._read_interval():
            self._start_generation(goal)

    def _read_interval(self) -> bool:
        try:
            lower, upper = int(self.min_minutes.get()), int(self.max_minutes.get())
            valid = 1 <= lower <= upper <= MAX_INTERVAL_MINUTES
        except ValueError:
            valid = False
        if not valid:
            self.goal_hint.set(f"随机间隔请输入 1 到 {MAX_INTERVAL_MINUTES} 分钟，最短不能大于最长。")
            return False
        self.goal_hint.set("")
        if self.schedule.minutes != (lower, upper):
            self._cancel_tick()
            self.schedule.minutes = (lower, upper)
        return True

    def _retry_generation(self) -> None:
        self._submit_generation(self.round.request_refill(retry=True))
        self._render_status()

    def _start_generation(self, goal: str) -> None:
        if self._closing or self.practice_window is not None:
            return
        if goal != self.round.goal:
            self._cancel_tick()
            self._hide_reminder()
        self._submit_generation(self.round.start_generation(goal))
        self._ensure_countdown()

    def _submit_generation(self, request_id: int | None) -> None:
        if request_id is not None:
            self.generation.submit(request_id, self.round.goal)

    def _toggle_pause(self) -> None:
        if self._closing:
            return
        if self.round.paused:
            if not self._read_interval():
                return
            self._submit_generation(self.round.resume())
            self._ensure_countdown()
        else:
            self.round.pause()
            self._cancel_tick()
            self._hide_reminder()
            self._render_status()

    def _use_builtin(self) -> None:
        if self._closing or self.practice_window is not None or not self._read_interval():
            return
        self._cancel_tick()
        self._hide_reminder()
        self.round.use_builtin()
        self._ensure_countdown()

    def _show_reminder(self) -> None:
        question = self.round.next_question
        if question is None:
            return
        self.schedule.cancel()
        self.reminder_window = ReminderWindow(
            self.root, title=question.title, family=self.family,
            on_open=self._on_ask_clicked, on_later=self._remind_later,
        )
        self._render_status()

    def _hide_reminder(self) -> None:
        if self.reminder_window is not None:
            self.reminder_window.destroy()
            self.reminder_window = None

    def _remind_later(self) -> None:
        self._hide_reminder()
        self._ensure_countdown()

    def _on_ask_clicked(self) -> None:
        """唯一的出题入口；已有窗口时只把它拎到前面。"""
        if self.practice_window is not None and self.practice_window.winfo_exists():
            self.practice_window.lift()
            self.practice_window.focus_force()
            return

        if self._closing:
            return
        item = self.round.take_question()
        if item is None:
            return
        self._cancel_tick()
        self._hide_reminder()
        question, order = item
        self.practice_window = PracticeWindow(
            self.root,
            question=question,
            family=self.family,
            order=order,
            total=self.round.total if not self.round.goal else None,
            source=self.round.source,
            on_close=self._on_practice_closed,
            on_exit_program=self._on_root_close,
            on_review_request=self._request_review,
        )
        self._submit_generation(self.round.request_refill())
        self._render_status()

    def _on_practice_closed(self, result: str) -> None:
        self.practice_window = None
        if result == "submitted":
            self.submitted += 1
        elif result == "skipped":
            self.skipped += 1
        self._render_stats()
        self._ensure_countdown()

    def _set_ask_enabled(self, enabled: bool) -> None:
        if enabled:
            self.ask_button.configure(state=tk.NORMAL, bg=PRIMARY, cursor="hand2")
        else:
            self.ask_button.configure(
                state=tk.DISABLED, bg=PRIMARY_DISABLED, cursor="arrow"
            )

    # ------------------------------------------------------------ 点评队列

    def _request_review(self, question: Question, answer: str) -> int:
        """给窗口发一个全局唯一的 request_id，并把活交给后台线程。"""
        self._review_seq += 1
        request_id = self._review_seq
        self.service.submit(request_id, question.prompt, question.reference, answer)
        return request_id

    def _drain_results(self) -> None:
        self._poll_job = None
        if self._closing:
            return
        for outcome in self.service.drain():
            self._handle_outcome(outcome)
        for outcome in self.generation.drain():
            if self.round.receive_generation(outcome):
                self._ensure_countdown()
        if not self._closing:
            self._poll_job = self.root.after(self.poll_interval_ms, self._drain_results)

    def _handle_outcome(self, outcome: ReviewOutcome) -> None:
        """关键边界：窗口没了 / 请求号过期，一律丢弃，不碰已销毁的控件。"""
        win = self.practice_window
        stale = (
            win is None
            or not win.winfo_exists()
            or win._request_token != outcome.request_id
        )
        if stale:
            self.reviews_dropped += 1
            self._render_stats()
            return

        win.receive_review(outcome)
        if outcome.ok:
            self.reviews_ok += 1
        else:
            self.reviews_failed += 1
        self._render_stats()

    # ------------------------------------------------------------ 退出

    def _on_root_close(self) -> None:
        self._closing = True
        self._cancel_tick()
        self._hide_reminder()
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        self.service.shutdown()
        self.goal_var.trace_remove("write", self._goal_trace)
        if self.practice_window is not None:
            try:
                self.practice_window._stop_dots()
                self.practice_window._cancel_jobs()
                self.practice_window.destroy()
            except tk.TclError:
                pass
            self.practice_window = None
        self.root.destroy()
