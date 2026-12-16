"""隐藏 Tkinter 主窗口，仅在后端调度到期时弹出练习。"""

import threading
import tkinter as tk
from tkinter import messagebox
from datetime import datetime, timezone
import sqlite3
from uuid import uuid4
import webbrowser

from backend.app.db.history import HistoryStore
from backend.app.api.schemas import CodeFeedbackRequest
from backend.app.domain.favorites import DEFAULT_FOLDER_NAME, FavoriteQuestion
from backend.app.domain.history import AttemptState, PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.services.scheduler import PracticeScheduler, ScheduledQuestion
from backend.app.services.favorites import FavoriteService
from backend.app.services.practice import PracticeService

from .api_client import PracticeApiClient
from .practice_window import PracticeWindow
from .review_worker import ReviewService
from .skill_windows import open_skill_window
from .widgets import pick_ui_font


class BackgroundPractice:
    def __init__(
        self, root: tk.Tk, scheduler: PracticeScheduler, backend: PracticeApiClient,
        exit_requested: threading.Event, history: HistoryStore, favorites: FavoriteService | None = None,
        practice: PracticeService | None = None,
    ) -> None:
        self.root = root
        self.scheduler = scheduler
        self.exit_requested = exit_requested
        self.history = history
        self.favorites = favorites
        self._favorite_saved = False
        self.reviews = ReviewService(backend)
        self.backend = backend
        self._skill_actions = {
            "resolve_code": practice.code_exercise if practice else lambda _code_id: None,
            "submit_code": self._record_code_submission,
            "review_code": self._review_code,
            "recall": self._record_card_recall,
        }
        self.family = pick_ui_font(root)
        self.window: PracticeWindow | None = None
        self._review_id = 0
        self._scheduled: ScheduledQuestion | None = None
        self._attempt_id = ""
        self._code_attempt_id: str | None = None
        self._recorded = False

    def poll(self) -> None:
        if self.exit_requested.is_set():
            self.reviews.shutdown()
            if self.window is not None:
                self.window.close()
            self.root.quit()
            return

        for outcome in self.reviews.drain():
            if self.window is not None:
                self.window.receive_review(outcome)
        if self.scheduler.take_window_request() and self.window is not None:
            self.window.reveal()
        if self.window is None:
            due = self.scheduler.take_due()
            if due is not None:
                self._scheduled = due
                self._attempt_id = uuid4().hex
                self._code_attempt_id = None
                self._recorded = False
                self._favorite_saved = False
                self.window = open_skill_window(
                    self.root, due, family=self.family, actions=self._skill_actions,
                    on_close=self._closed_question,
                    on_exit_program=self.request_exit,
                    on_open_settings=self.open_settings,
                    on_review_request=self._review,
                    on_favorite=self._toggle_favorite if self.favorites is not None else None,
                    read_favorite=self._read_favorite if self.favorites is not None else None,
                )
        self.root.after(150, self.poll)

    def open_settings(self) -> None:
        url = self.backend.base_url
        try:
            if webbrowser.open(url):
                return
        except (OSError, webbrowser.Error):
            pass
        messagebox.showerror("打开设置", f"无法打开默认浏览器。请在浏览器访问 {url}", parent=self.window)

    def request_exit(self) -> None:
        self.scheduler.stop()
        self.exit_requested.set()

    def _read_favorite(self) -> bool:
        if self.favorites is not None:
            try:
                self._favorite_saved = self.favorites.store.contains(self._attempt_id)
            except sqlite3.Error:
                pass
        return self._favorite_saved

    def _toggle_favorite(self) -> bool:
        scheduled, window, favorites = self._scheduled, self.window, self.favorites
        if scheduled is None or window is None or favorites is None:
            return False
        attempt_id = self._attempt_id
        try:
            if favorites.store.contains(attempt_id):
                favorites.remove(attempt_id)
            else:
                attempt = self.history.get(attempt_id)
                goal, focus = self._history_scope(scheduled)
                item = FavoriteQuestion.from_attempt(attempt) if attempt else FavoriteQuestion(
                    attempt_id, goal, focus, scheduled.question,
                )
                pending = favorites.begin(item)
                approved = messagebox.askyesno("收藏题目", f"将「{pending.title}」加入{DEFAULT_FOLDER_NAME}？", parent=window)
                favorites.finish(pending.request_id, approved)
            return self._read_favorite()
        except (sqlite3.Error, LookupError):
            messagebox.showerror("收藏题目", "无法更新收藏，请重试。", parent=window)
            return self._read_favorite()

    def _review(self, question: Question, answer: str) -> int:
        self._review_id += 1
        if not self._recorded:
            self._recorded = self._record_attempt("pending", answer)
        store, attempt_id = self.history, self._attempt_id
        self.reviews.submit(
            self._review_id, question.prompt, question.reference, answer,
            practice_question=question,
            on_outcome=(lambda result: store.complete_review(attempt_id, result.result)) if self._recorded else None,
        )
        return self._review_id

    def _record_attempt(
        self, state: AttemptState, answer: str = "", review: ReviewResult | None = None,
        *, attempt_id: str | None = None,
    ) -> bool:
        scheduled = self._scheduled
        if scheduled is None:
            return False
        goal, focus = self._history_scope(scheduled)
        try:
            self.history.add(PracticeAttempt(
                id=attempt_id or self._attempt_id, goal=goal, focus=focus,
                question=scheduled.question, answer=answer, created_at=datetime.now(timezone.utc), state=state, review=review,
            ))
        except sqlite3.Error:
            messagebox.showerror("学习记录", "无法保存学习记录，请检查本机数据目录。", parent=self.root)
            return False
        return True

    def _record_code_submission(self, source: str, verdict: str) -> None:
        self._code_attempt_id = self._attempt_id if self._code_attempt_id is None else uuid4().hex
        self._record_attempt("reviewed", source, ReviewResult(code_verdict=verdict), attempt_id=self._code_attempt_id)

    def _record_card_recall(self, value: str) -> None:
        self._record_attempt("reviewed", value)

    def _review_code(self, request: CodeFeedbackRequest) -> int:
        self._review_id += 1
        attempt_id = self._code_attempt_id

        def save(outcome) -> None:
            if attempt_id is not None and outcome.ok and outcome.result is not None:
                self.history.save_code_feedback(attempt_id, outcome.result)

        self.reviews.submit_job(self._review_id, lambda: self.backend.review_code(request), on_outcome=save)
        return self._review_id

    @staticmethod
    def _history_scope(scheduled: ScheduledQuestion) -> tuple[str, str]:
        if scheduled.settings.skill.history_goal:
            return scheduled.settings.skill.history_goal, ""
        return scheduled.settings.goal, scheduled.settings.focus

    def _closed_question(self, result: str) -> None:
        if result == "skipped" and self._code_attempt_id is None:
            self._record_attempt("skipped")
        self.window = None
        self._scheduled = None
        self.scheduler.finish_question()
