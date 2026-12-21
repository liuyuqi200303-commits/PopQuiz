"""离线冒烟测试：python -m desktop.tests.smoke

不用联网、不用 API Key。覆盖倒计时、点评、按目标出题与本轮题队列。
全部通过后打印 SMOKE TEST OK。
"""

from __future__ import annotations

import gc
import json
import os
import sys
import threading
import time
import tkinter as tk
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import ANY, patch

from backend.app.db.history import HistoryStore
from backend.app.db.favorites import FavoriteStore
from backend.app.db.settings import SettingsStore
from backend.app.workflows.generation import build_generation_workflow
from backend.app.services.practice import PracticeService
from backend.app.services.favorites import FavoriteService
from backend.app.services.question_validation import parse_questions
from backend.app.services.scheduler import FLASHCARD_REVIEW_DELAY, PracticeScheduler
from desktop import app as qa
from desktop.background import BackgroundPractice
from desktop.local_server import local_api
from desktop.model_key import LocalModelKey
from desktop.practice_round import RoundPhase
from desktop.reminder_schedule import ReminderSchedule
from desktop.reminder_window import _work_area
from desktop.review_worker import ReviewOutcome, ReviewService
from backend.app.domain.models import PracticeError, Question, ReviewResult
from backend.app.domain.code_bank import CODE_STUDY_GOAL
from backend.app.integrations.python_sandbox import SandboxResult, _failure_result
from backend.app.domain.fill_blanks import split_fill_blanks
from backend.app.domain.question_bank import QUESTIONS
from backend.app.integrations.bailian import (
    BailianReviewer,
    MissingKeyReviewer,
    build_reviewer,
    parse_review,
)

from backend.tests.test_api import FakeModel, test_fastapi_routes, test_local_api_lifecycle
from backend.tests.test_code_generation import test_checked_ai_code_questions_and_builtin_fallback
from backend.tests.test_history import test_history_filters_delete_and_reload
from backend.tests.test_knowledge_profile import test_knowledge_profile
from backend.tests.test_adaptive_practice import test_adaptive_practice
from backend.tests.test_learning_plan import test_daily_plan
from backend.tests.test_notes import (
    test_notes_import_retrieval_and_citations, test_notes_rank_body_ahead_of_attribution,
    test_optional_hybrid_notes_caches_vectors_and_falls_back,
    test_word_and_pdf_import_retrieval,
    test_verify_each_sourced_answer_before_enqueuing,
    test_incomplete_note_explanation_uses_targeted_repair,
)
from backend.tests.test_favorites import test_favorites_resume_cancel_and_replay
from backend.tests.test_learning_memory import (
    test_memory_guides_next_batch_for_matching_direction, test_model_selects_one_scoped_learning_tool,
)
from backend.tests.test_reference_check import (
    test_open_answer_uses_rubric_without_reference_or_arbitration,
    test_practice_review_routes_only_conflicts_to_arbitration,
    test_question_validity_precedes_answer_comparison,
    test_local_review_routes,
    test_quick_choice_routes,
)
from backend.tests.test_question_audit import (
    test_question_audit_roles_and_verdicts,
    test_question_audit_stops_on_solver_failure,
)
from backend.tests.test_settings import (
    test_fixed_ten_second_test_interval, test_web_runtime_environment, test_web_settings_access_and_persistence,
)
from backend.tests.test_shared import test_shared_accounts_and_device_reminders
from backend.tests.test_run_log import test_agent_run_log, test_model_usage

# ---------------------------------------------------------------- 测试替身


class FakeReviewer:
    """模拟百炼：可配延迟和失败次数，并记录每次调用。"""

    def __init__(
        self,
        *,
        delay: float = 0.05,
        fail_times: int = 0,
        retryable: bool = True,
        mode: str = "ok",
        gate: threading.Event | None = None,
    ) -> None:
        self.delay = delay
        self.fail_times = fail_times
        self.retryable = retryable
        self.mode = mode
        self.gate = gate
        self.calls: list[dict] = []
        self.max_concurrent = 0
        self._concurrent = 0
        self._lock = threading.Lock()

    def describe(self) -> str:
        return "FakeReviewer（离线）"

    def review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult:
        with self._lock:
            self.calls.append(
                {
                    "question": question_prompt,
                    "reference": reference,
                    "answer": answer,
                    "thread": threading.current_thread().name,
                }
            )
            self._concurrent += 1
            self.max_concurrent = max(self.max_concurrent, self._concurrent)
            should_fail = len(self.calls) <= self.fail_times

        try:
            if self.gate is not None:
                assert self.gate.wait(15), "等待测试释放点评请求"
            time.sleep(self.delay)
            if should_fail:
                raise PracticeError("模拟：百炼请求超时", retryable=self.retryable)
            if self.mode == "garbage":
                return parse_review("我觉得回答还行，可以再补一点工具重试的内容。")
            return ReviewResult(
                correct_points=(
                    "点出了 ReAct 是 Thought/Action/Observation 交替。",
                    "提到了用最大步数兜底。",
                ),
                supplement_points=(
                    "没有解释工具 schema 描述不清这个根因。",
                    "缺少对重复调用做指纹检测的具体做法。",
                ),
            )
        finally:
            with self._lock:
                self._concurrent -= 1


def pump(root: tk.Tk, times: int = 8) -> None:
    for _ in range(times):
        root.update()


def pump_until(root: tk.Tk, predicate, *, timeout: float = 5.0, what: str = "条件") -> None:
    """驱动 Tk 事件循环直到条件成立（真正的线程 + after 轮询）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"等待超时：{what}")


class ManualClock:
    seconds = 0.0

    def __call__(self) -> float:
        return self.seconds


def make_app(
    reviewer, *, generator=None, builtin: bool = True, schedule=None,
) -> tuple[tk.Tk, qa.QuizApp]:
    root = tk.Tk()
    source = PracticeService(generator) if generator is not None else None
    app = qa.QuizApp(root, reviewer=reviewer, generator=source, poll_interval_ms=50, schedule=schedule)
    if builtin:
        app.builtin_button.invoke()
    pump(root)
    return root, app


def submit_answer(app: qa.QuizApp, text: str) -> qa.PracticeWindow:
    app._on_ask_clicked()
    pump(app.root)
    win = app.practice_window
    win.answer.insert("1.0", text)
    win._on_submit()
    pump(app.root, 3)
    return win


# ---------------------------------------------------------------- 纯逻辑测试


def test_parser() -> None:
    separated = parse_review('{"correct_points":["观点清楚"],'
                             '"improvements":[{"feedback":"题目要求举例，但回答遗漏了例子","topic":"观点举例"}],'
                             '"extension_points":["尝试使用另一种衔接词"]}')
    assert separated.feedback_separated and separated.weak_topics == ("观点举例",)
    assert separated.extension_points == ("尝试使用另一种衔接词",)
    assert len(separated.supplement_points) == 1
    older = parse_review('{"supplement_points":["换个例子"],"weak_topics":["例子"]}')
    assert older.supplement_points == ("换个例子",) and not older.weak_topics

    r = parse_review(
        '```json\n{"correct_points": ["说到 A"], '
        '"supplement_points": ["少了 B", "少了 C"]}\n```'
    )
    assert r.correct_points == ("说到 A",)
    assert r.supplement_points == ("少了 B", "少了 C")
    assert not r.degraded

    # 中文键 + 字符串而不是数组，也应该能兜住
    r = parse_review('{"答对的点": "只答对一点", "可补充的点": "再补一点"}')
    assert r.correct_points == ("只答对一点",)
    assert r.supplement_points == ("再补一点",)

    # 完全不是 JSON：退化成原文，不能丢内容
    r = parse_review("模型今天不想输出 JSON。")
    assert r.degraded is True
    assert r.supplement_points == ("模型今天不想输出 JSON。",)

    # 空对象：标记为退化，避免界面显示"全对"
    r = parse_review("{}")
    assert r.degraded is True and r.correct_points == ()


def test_reviewer_selection() -> None:
    old = os.environ.pop("DASHSCOPE_API_KEY", None)
    try:
        reviewer = build_reviewer()
        assert isinstance(reviewer, MissingKeyReviewer)
        assert "DASHSCOPE_API_KEY" in reviewer.describe()
        try:
            reviewer.review("题", "参考", "答")
        except PracticeError as exc:
            assert exc.retryable is False, "缺 Key 重试也没用，应标记不可重试"
        else:
            raise AssertionError("缺 Key 时应抛 PracticeError")
    finally:
        if old is not None:
            os.environ["DASHSCOPE_API_KEY"] = old

    # 有 Key 时构造百炼客户端，模型仍可由环境变量覆盖。
    with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "sk-test-not-used", "DASHSCOPE_MODEL": ""}):
        reviewer = build_reviewer()
        assert isinstance(reviewer, BailianReviewer)
        assert reviewer.model == "qwen4-max"
        os.environ["DASHSCOPE_MODEL"] = "deepseek-v4.1-flash"
        assert build_reviewer().model == "deepseek-v4.1-flash"


def test_service_isolates_exceptions() -> None:
    """reviewer 抛非 PracticeError 时，线程不能静默死掉，要变成可重试的失败。"""

    class Boom:
        def review(self, *_args):
            raise ValueError("故意炸一下")

    service = ReviewService(Boom())
    service.submit(1, "题", "参考", "答")
    deadline = time.time() + 5
    outcomes = []
    while time.time() < deadline and not outcomes:
        outcomes = service.drain()
        time.sleep(0.02)
    assert len(outcomes) == 1
    assert outcomes[0].ok is False
    assert "ValueError" in outcomes[0].error
    assert outcomes[0].retryable is True


# ---------------------------------------------------------------- 界面测试


def test_success_flow() -> None:
    release = threading.Event()
    fake = FakeReviewer(delay=0, gate=release)
    root, app = make_app(fake)
    try:
        assert app.model_var.get() == "点评：FakeReviewer（离线）"

        win = submit_answer(app, "ReAct 是 Thought->Action->Observation 循环，超步数就收口。")

        # 提交瞬间：进入结果页 + 点评中，按钮已禁用（防重复提交）
        assert win._phase == "result"
        assert win._review_pending is True
        assert win.review_status_var.get().startswith("点评中")
        assert str(win.submit_button["state"]) == "disabled"
        assert win.retry_button.winfo_manager() == "", "点评中不该出现重试按钮"

        # 重复提交：再点两次，不应产生第二个请求
        win._on_submit()
        win._on_submit()
        pump_until(root, lambda: bool(fake.calls), what="点评请求已开始")
        assert len(fake.calls) == 1, f"重复提交应被拦住，实际请求 {len(fake.calls)} 次"

        release.set()
        pump_until(
            root,
            lambda: win.review_status_var.get().startswith("完成"),
            what="点评完成",
        )

        assert app.reviews_ok == 1 and app.reviews_failed == 0
        assert win._review_pending is False
        body = win.review_text.get("1.0", "end-1c")
        assert "答对的点" in body and "可补充的点" in body
        assert "ReAct 是 Thought" in body and "schema 描述不清" in body
        assert win.review_text.tag_ranges("ok"), "答对的点应带高亮标记"
        assert "答对 2 条" in win.review_status_var.get()
        assert "已点评" in win.kicker_var.get()

        # 请求确实发生在后台线程，且带上了题目 + 参考答案 + 用户作答
        call = fake.calls[0]
        assert call["thread"].startswith("review-"), call["thread"]
        assert call["question"] == QUESTIONS[0].prompt
        assert call["reference"] == QUESTIONS[0].reference
        assert "ReAct" in call["answer"]
        assert fake.max_concurrent == 1

        # 参考答案和我的回答都还在
        assert win.ref_text.get("1.0", "end-1c") == QUESTIONS[0].reference
        assert "ReAct" in win.mine_text.get("1.0", "end-1c")

        # 关闭后计时恢复，统计里点评成功 +1
        win.close()
        pump(root, 3)
        assert app.practice_window is None
        assert app._tick_job is not None
        assert "点评成功 1" in app.stats_var.get()
    finally:
        release.set()
        app._on_root_close()
        pump(root, 2)


def test_failure_then_retry() -> None:
    fake = FakeReviewer(delay=0.3, fail_times=1)
    root, app = make_app(fake)
    try:
        win = submit_answer(app, "我随便写两句，先让它失败一次。")
        pump_until(
            root,
            lambda: win.review_status_var.get() == "失败",
            what="首次点评失败",
        )

        assert app.reviews_failed == 1
        body = win.review_text.get("1.0", "end-1c")
        assert "点评失败" in body and "模拟：百炼请求超时" in body
        assert win.retry_button.winfo_manager() != "", "可重试的失败要露出重试按钮"
        # 失败不影响参考答案、答案也没丢
        assert win.ref_text.get("1.0", "end-1c") == QUESTIONS[0].reference
        assert win._answer_text.startswith("我随便写两句")
        first_token = win._request_token

        # 点重试 -> 第二次成功（FakeReviewer.fail_times=1）
        win.retry_button.invoke()
        pump(root, 2)
        assert win._review_pending is True
        assert win._request_token > first_token, "重试必须换新的 request_id"
        assert "点评中" in win.review_status_var.get()

        pump_until(
            root,
            lambda: win.review_status_var.get().startswith("完成"),
            what="重试后点评完成",
        )
        assert len(fake.calls) == 2
        assert fake.calls[1]["answer"] == fake.calls[0]["answer"], "重试应复用同一份答案"
        assert win.retry_button.winfo_manager() == ""
        assert app.reviews_ok == 1 and app.reviews_failed == 1

        # 点评成功后连续点重试也不应再发请求
        win._on_retry()
        pump(root, 3)
        assert len(fake.calls) == 2
    finally:
        app._on_root_close()
        pump(root, 2)


def test_non_retryable_failure_hides_retry() -> None:
    fake = FakeReviewer(fail_times=1, retryable=False)
    root, app = make_app(fake)
    try:
        win = submit_answer(app, "缺 Key 的场景。")
        pump_until(
            root, lambda: win.review_status_var.get() == "失败", what="不可重试的失败"
        )
        assert win.retry_button.winfo_manager() == "", "不可重试的失败不该出现重试按钮"
        assert "重试通常没用" in win.review_text.get("1.0", "end-1c")
    finally:
        app._on_root_close()
        pump(root, 2)


def test_close_while_in_flight_drops_stale_result() -> None:
    fake = FakeReviewer(delay=0.5)  # 足够慢，保证关窗时请求还在飞
    root, app = make_app(fake)
    try:
        win = submit_answer(app, "这题我要在点评回来之前关窗。")
        assert win._review_pending is True
        token = win._request_token

        # 请求还在后台，直接关窗
        win.close()
        pump(root, 3)
        assert app.practice_window is None
        assert app._tick_job is not None, "关窗后倒计时应恢复"

        # 旧结果回来后必须被丢弃，且不能碰已销毁的控件
        pump_until(
            root,
            lambda: app.reviews_dropped == 1,
            timeout=6,
            what="旧点评结果被丢弃",
        )
        assert app.reviews_ok == 0 and app.reviews_failed == 0
        assert "丢弃旧结果 1" in app.stats_var.get()
        assert len(fake.calls) == 1 and token == 1

        # 丢弃后再开新窗口，工作完全正常
        fake.delay = 0.05
        win2 = submit_answer(app, "关窗后再来一题，点评要能正常显示。")
        pump_until(
            root,
            lambda: win2.review_status_var.get().startswith("完成"),
            what="后续点评正常",
        )
        assert app.reviews_ok == 1
        win2.close()
        pump(root, 3)
    finally:
        app._on_root_close()
        pump(root, 2)


def test_stale_result_does_not_overwrite_newer_retry() -> None:
    """慢的第一次请求 + 快速重试：旧结果不能覆盖新结果。"""
    fake = FakeReviewer(delay=0.6)
    root, app = make_app(fake)
    try:
        win = submit_answer(app, "先发一个慢请求。")
        old_token = win._request_token

        # 强行让窗口接受重试（真实 UI 里慢请求中点不到重试，这里测竞态兜底）
        win._review_pending = False
        win._review_failed = True
        fake.delay = 0.05
        win._on_retry()
        new_token = win._request_token
        assert new_token != old_token

        pump_until(
            root,
            lambda: win.review_status_var.get().startswith("完成"),
            timeout=6,
            what="新请求完成",
        )
        # 等慢的旧请求也回来
        pump_until(
            root,
            lambda: app.reviews_dropped == 1,
            timeout=6,
            what="旧请求被丢弃",
        )
        assert win._request_token == new_token
        assert win.review_status_var.get().startswith("完成"), "旧结果不能把状态改回别的"
        assert app.reviews_ok == 1
    finally:
        app._on_root_close()
        pump(root, 2)


def test_garbage_model_output_is_shown_not_lost() -> None:
    fake = FakeReviewer(mode="garbage")
    root, app = make_app(fake)
    try:
        win = submit_answer(app, "随便答。")
        pump_until(
            root,
            lambda: win.review_status_var.get().startswith("完成"),
            what="非 JSON 输出也能展示",
        )
        body = win.review_text.get("1.0", "end-1c")
        assert "我觉得回答还行" in body
        assert "未按结构化格式返回" in body
    finally:
        app._on_root_close()
        pump(root, 2)


def test_single_window_and_countdown_still_work() -> None:
    fake = FakeReviewer(delay=0.0)
    clock = ManualClock()
    draws = []

    def choose(lower, upper):
        draws.append((lower, upper))
        return (lower + upper) // 2

    root, app = make_app(fake, builtin=False, schedule=ReminderSchedule(clock=clock, choose_seconds=choose))
    try:
        app.min_minutes.set("7")
        app.max_minutes.set("3")
        app.builtin_button.invoke()
        assert app.goal_hint.get() and not draws
        app.min_minutes.set("2")
        app.builtin_button.invoke()
        assert draws == [(120, 180)] and app.schedule.remaining == 150
        app._on_ask_clicked()
        pump(root)
        win = app.practice_window
        assert win is not None
        assert app._tick_job is None, "开窗应暂停倒计时"

        app._on_ask_clicked()
        pumps = [c for c in root.winfo_children() if isinstance(c, tk.Toplevel)]
        assert pumps == [win], f"只允许一个练习窗口，实际 {pumps}"

        # 空提交仍然只提示
        win._on_submit()
        assert win._phase == "answer" and "还没写内容" in win.hint_var.get()
        assert fake.calls == []

        # 跳过 -> 不触发点评，倒计时恢复
        win._on_skip()
        pump(root, 3)
        assert app.practice_window is None
        assert app.skipped == 1 and fake.calls == []
        assert app._tick_job is not None

        # 到点先显示提醒，不取题；稍后会重新抽取间隔。
        clock.seconds += 150
        pump_until(
            root,
            lambda: app.reminder_window is not None,
            timeout=4,
            what="倒计时显示提醒",
        )
        assert app.practice_window is None and app.round.remaining == 2
        assert app._tick_job is None and root.grab_current() is None
        reminder = app.reminder_window
        _, _, right, bottom = _work_area(reminder)
        assert right - reminder.winfo_rootx() - reminder.winfo_width() == 16
        assert bottom - reminder.winfo_rooty() - reminder.winfo_height() == 16
        if sys.platform == "win32":
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(app.reminder_window.winfo_id(), 2)
            assert user32.GetWindowLongW(hwnd, -20) & 0x08000000

        app.reminder_window.later_button.invoke()
        assert app.reminder_window is None and app.round.remaining == 2
        assert draws == [(120, 180)] * 3
        clock.seconds += 150
        pump_until(root, lambda: app.reminder_window is not None, what="稍后再次提醒")
        app.reminder_window.answer_button.invoke()
        assert app.reminder_window is None
        assert app.practice_window.question is QUESTIONS[1]
        app.practice_window.close()
        pump(root, 3)
    finally:
        app._on_root_close()
        pump(root, 2)


def test_window_layout_fits() -> None:
    root = tk.Tk()
    root.withdraw()
    scaling = root.tk.call("tk", "scaling")
    root.tk.call("tk", "scaling", 2.0)
    example = "Despite the ambiguous instructions, most students managed to finish. "
    question = Question(
        title="语境猜词与造句",
        prompt="阅读下面的内容，猜测单词含义并另外造句。" + example * 6,
        reference="参考用法和造句示例。",
    )
    win = qa.PracticeWindow(
        root, question=question, family=qa.pick_ui_font(root), order=5, total=None,
        source="AI 出题", on_close=lambda _result: None,
        on_review_request=lambda *_args: 1, automatic=True,
    )
    try:
        win.geometry("520x470")
        pump(root)
        win.answer.insert("1.0", "My answer")
        win._on_submit()
        win.receive_review(ReviewOutcome(
            request_id=1, ok=True, result=ReviewResult(
                supplement_points=tuple(f"建议 {index}：{example}" for index in range(1, 8))
            ),
        ))
        pump(root)
        assert not win.prompt_card.winfo_ismapped()
        assert win.result_tabs.index(win.result_tabs.select()) == 0
        assert win.review_text.winfo_height() >= 130
        assert win.review_text.dlineinfo("1.0") is not None
        win.review_text.see("end-2c")
        pump(root)
        assert win.review_text.yview()[1] == 1.0

        for tab, widget, exact in (
            (1, win.ref_text, question.reference),
            (2, win.mine_text, "My answer"),
        ):
            win.result_tabs.select(tab)
            pump(root)
            assert widget.winfo_height() >= 130
            assert widget.get("1.0", "end-1c") == exact
        win.result_tabs.select(3)
        pump(root)
        assert win.result_tabs.tab(3, "text") == "题目"
        bottom = win.close_button.winfo_rooty() - win.winfo_rooty() + win.close_button.winfo_height()
        assert bottom <= win.winfo_height()
        win._render_confirmation("本题暂不判断正误。")
        assert win.review_status_var.get() == "未给出正误点评"
        assert "继续下一题" in win.review_text.get("1.0", "end-1c")
        assert win.close_button["state"] == tk.NORMAL
    finally:
        win.close()
        root.tk.call("tk", "scaling", scaling)
        root.destroy()


def test_choice_widgets_and_answer_preview() -> None:
    root = tk.Tk()
    root.withdraw()
    scaling = root.tk.call("tk", "scaling")
    root.tk.call("tk", "scaling", 2.0)
    submitted = []
    cases = (
        ("速度与加速度的关系辨析",
         "（单选）关于速度和加速度，下列说法正确的是： Ａ．速度变化快的物体加速度较大"
         " Ｂ．物体的速度为零时，加速度一定为零 Ｃ．速度越大，加速度一定越大 Ｄ．加速度大小和速度大小总是相同",
         "最终答案：A", tk.Radiobutton, (1, 0), "A"),
        ("词汇多选", "选择所有表示放弃的词。 A. abandon B. acquire C. quit",
         "最终答案：A, C", tk.Checkbutton, (2, 0, 1, 1), "A, C"),
        ("旧题", "选择一个词：A. 放弃 C. 坚持", "A", None, (), "A"),
    )
    try:
        for title, prompt, reference, widget_type, clicks, expected in cases:
            win = qa.PracticeWindow(
                root, question=Question(title, prompt, reference, assessment_mode="objective"),
                family=qa.pick_ui_font(root), order=1, total=None, source="AI 出题",
                on_close=lambda _result: None,
                on_review_request=lambda _question, answer: submitted.append(answer) or len(submitted),
                automatic=True, verify_reference=True,
            )
            try:
                win.geometry("520x470")
                pump(root)
                before = len(submitted)
                assert not win.preview_card.winfo_ismapped()
                if widget_type:
                    assert win.prompt_card is None and win.answer is None and len(win.choice_buttons) == len(win.choice.options)
                    content = win.choice_buttons[0].master
                    assert content.get("1.0", "2.0").strip() == win.choice.stem
                    assert all(button.master is content for button in win.choice_buttons)
                    assert all(isinstance(button, widget_type) and button.winfo_ismapped() for button in win.choice_buttons)
                    card_bottom = win.answer_card.winfo_rooty() + win.answer_card.winfo_height()
                    assert all(button.winfo_rooty() + button.winfo_height() <= card_bottom for button in win.choice_buttons)
                    win.submit_button.invoke()
                    assert win.hint_var.get() == "请先选择选项。"
                    for index in clicks:
                        win.choice_buttons[index].invoke()
                else:
                    assert win.answer is not None and not win.choice_buttons
                    win.answer.insert("1.0", expected)
                win.preview_button.invoke()
                pump(root)
                assert win.preview_card.winfo_ismapped() and win.preview_text.get("1.0", "end-1c") == reference
                assert win.get_answer() == expected and len(submitted) == before
                bottom = win.preview_button.winfo_rooty() - win.winfo_rooty() + win.preview_button.winfo_height()
                assert bottom <= win.winfo_height()
                win.preview_button.invoke()
                pump(root)
                assert not win.preview_card.winfo_ismapped() and win.get_answer() == expected
                win.submit_button.invoke()
                assert len(submitted) == before + 1 and submitted[-1] == expected
                assert win.ref_text.get("1.0", "end-1c") == "参考答案尚在核验。"
                win.receive_review(ReviewOutcome(
                    request_id=len(submitted), ok=True, result=ReviewResult(confirmation_reason="答案未核实。"),
                ))
                assert win.ref_text.get("1.0", "end-1c") == f"出题时的候选答案（尚未核实）\n\n{reference}"
                win.receive_review(ReviewOutcome(request_id=len(submitted), ok=True,
                    result=ReviewResult(verified_reference=reference, objective_verdict="correct")))
                assert win.review_status_var.get() == "回答正确"
                assert win.result_tabs.tab(0, "text") == "判题结果"
            finally:
                win.close()
                gc.collect()
    finally:
        root.tk.call("tk", "scaling", scaling)
        root.destroy()


def test_inline_fill_blank_layout() -> None:
    assert split_fill_blanks("请解释 Python 的 __init__() 方法。") == ()
    assert split_fill_blanks("速度的单位是（  ）。", title="基础填空") == ("速度的单位是", "。")
    assert split_fill_blanks("加速度的单位为＿＿＿。") == ("加速度的单位为", "。")
    root = tk.Tk()
    root.withdraw()
    submitted = []
    prompt = "速度的单位是___，加速度的单位是___。"
    source = "高中物理.md › 运动学（第 4 行）"
    win = qa.PracticeWindow(
        root, question=Question("单位填空", prompt, "m/s 和 m/s²", sources=(source,)),
        family=qa.pick_ui_font(root), order=1, total=None, source="AI 出题",
        on_close=lambda _result: None,
        on_review_request=lambda _question, answer: submitted.append(answer) or 1,
        automatic=True,
    )
    try:
        win.geometry("520x470")
        pump(root)
        assert win.prompt_card is None and win.answer is None
        first, second = win.fill_entries
        content = first.master
        assert second.master is content and all(entry.winfo_ismapped() for entry in (first, second))
        parts = [(kind, value) for kind, value, _ in content.dump("1.0", "end-1c", text=True, window=True)]
        assert parts == [
            ("text", "速度的单位是"), ("window", str(first)),
            ("text", "，加速度的单位是"), ("window", str(second)), ("text", "。"),
        ]
        win.submit_button.invoke()
        assert win.hint_var.get() == "请先填写空格。" and submitted == []
        second.insert(0, "m/s²")
        assert win.get_answer() == "第 1 空：未填写\n第 2 空：m/s²"
        win.preview_button.invoke()
        assert source in win.preview_text.get("1.0", "end-1c")
        win.preview_button.invoke()
        first.insert(0, "m/s")
        win.submit_button.invoke()
        assert submitted == ["第 1 空：m/s\n第 2 空：m/s²"]
    finally:
        win.close()
        root.destroy()


def question_payload(goal: str) -> dict:
    return {
        "questions": [
            {
                "title": f"问题 {index}",
                "prompt": f"{goal} 的知识点 {index} 如何解释？",
                "reference": f"参考要点 {index}",
                "tags": [goal],
                "difficulty": "中等",
            }
            for index in range(1, 6)
        ]
    }


def test_question_parser() -> None:
    payload = question_payload("检查点")
    reading_prompt = (
        "阅读下面的短文，用英文回答问题。 "
        "On Saturday mornings, Mia walks to the library near her apartment to borrow a book. "
        "When the weather is warm, she reads in the park for half an hour before going home "
        "to have lunch with her sister, who has already spent the morning helping at the local "
        "market and usually brings back fresh bread and fruit for them to share. "
        "Where does Mia read when the weather is warm? Answer in a complete English sentence "
        "and identify the detail in the passage that supports your answer."
    )
    payload["questions"][1]["prompt"] = reading_prompt
    questions = parse_questions(f"```json\n{json.dumps(payload)}\n```")
    assert len(questions) == 5
    assert questions[0].tags == ("检查点",)
    explicit = question_payload("口语")
    explicit["questions"][0].update(assessment_mode="open", rubric=["回答切题"])
    assert parse_questions(json.dumps(explicit))[0].rubric == ("回答切题",)
    choice = question_payload("词义")
    choice["questions"][0].update(prompt="单选：abandon 的意思是？ A. 放弃 B. 获得",
                                 assessment_mode="objective", reference="最终答案：A\n解析：放弃。")
    assert parse_questions(json.dumps(choice))[0].assessment_mode == "objective"
    assert len(reading_prompt) > 420 and questions[1].prompt == reading_prompt
    assert questions[-1].reference == "参考要点 5"

    invalid = ["不是 JSON", '{"questions": []}', '{"questions": [1, 2, 3, 4, 5]}',
               json.dumps([payload])]
    for change in (
        {"prompt": " "}, {"title": None}, {"tags": "检查点"}, {"tags": [3]},
        {"difficulty": "未知"}, {"reference": ""}, {"prompt": "长" * 901},
        {"prompt": payload["questions"][0]["prompt"]},
    ):
        broken = question_payload("检查点")
        broken["questions"][-1].update(change)
        invalid.append(json.dumps(broken))
    for change in ({"reference": "C"}, {"reference": "A. 获得"},
                   {"prompt": "单选：abandon 的意思是？ A. 放弃 C. 获得"}):
        broken = {"questions": [dict(item) for item in choice["questions"]]}
        broken["questions"][0].update(change)
        invalid.append(json.dumps(broken))
    for response in invalid:
        try:
            parse_questions(response)
        except PracticeError as exc:
            assert exc.retryable
        else:
            raise AssertionError(f"接受了无效题目：{response}")


def test_generation_rejects_incomplete_and_incorrect_calculated_questions() -> None:
    payload = question_payload("客观题校验")
    vector = (
        "判定规则：若 A 的每个分量都小于或等于 B，且至少一项严格小于，则 A 对应事件先于 B。"
        "现有三个事件向量：A=(1, 2)、B=(2, 2)、C=(2, 1)。下列关于先后关系的说法哪些正确？（多选） "
        "A. A 先于 B B. B 先于 C C. A 先于 C D. C 先于 B"
    )

    def parse(prompt: str, reference: str) -> Question:
        payload["questions"][0].update(prompt=prompt, reference=reference, assessment_mode="objective")
        return parse_questions(json.dumps(payload))[0]

    assert parse(vector, "最终答案：D、A").reference == "最终答案：D、A"
    assert parse("计算 0.1 + 0.2。", "最终答案：0.3").reference.endswith("0.3")
    assert parse("求值：1 ÷ 3", "最终答案：1/3").reference.endswith("1/3")
    assert parse("请写出幂等键的作用。", "用于辨别重复请求").reference == "用于辨别重复请求"
    unsupported = vector.replace("哪些正确", "哪些错误")
    assert parse(unsupported, "B、C").reference == "B、C"
    for prompt, reference, message in (
        ("请解释幂等键的作用。它标识的粒度是", "同一个逻辑操作。", "题干结尾不完整"),
        ("两个请求同时到达会怎样？", "最终答案：两个请求可能同时通过", "参考答案结尾不完整"),
        ("两个请求同时到达会怎样？", "最终答案：可能重复写入。\n解析：", "参考答案结尾不完整"),
        ("计算 18 + 27。", "44", "独立计算结果为 45"),
        ("Calculate 1 / 0.", "0", "除数不能为零"),
        (vector, "A", "独立计算结果为 A, D"),
        (vector.replace("多选", "单选"), "A", "正确选项数量与题型不符"),
    ):
        try:
            parse(prompt, reference)
        except PracticeError as exc:
            assert exc.retryable and message in str(exc), str(exc)
        else:
            raise AssertionError(f"未拦截无效题目：{message}")

    workflow = build_generation_workflow(lambda _goal: json.dumps(payload))
    rejected = workflow.invoke({"goal": "向量时钟"})
    assert rejected["error"]["stage"] == "validate" and "questions" not in rejected


def test_note_answer_evidence_and_branch_order() -> None:
    payload = question_payload("幂等请求")
    item = payload["questions"][0]

    def parse(materials=None):
        return parse_questions(json.dumps(payload), materials)[0]

    def reject(message, materials=None):
        try:
            parse(materials)
        except PracticeError as exc:
            assert message in str(exc), str(exc)
        else:
            raise AssertionError(f"未拦截：{message}")

    item.update(
        title="幂等重试的完整流程排序", prompt="步骤顺序被打乱，请给出正确的执行顺序。 A. 返回结果 B. 检查键 C. 比对载荷 D. 执行业务",
        reference="最终答案：B, C, D, A\n解析：若键已存在则比对载荷；若键不存在则执行业务。",
    )
    reject("流程包含条件分支")
    item["prompt"] += "请按键是否存在分别给出步骤。"
    reject("流程包含条件分支")
    item["reference"] = "若键已存在，先检查键再比对载荷。若键不存在，先检查键再执行业务。"
    assert parse().reference.startswith("若键已存在")
    item.update(title="发送前的操作排序", prompt="请给出正确的执行顺序。 A. 递增计数 B. 发送消息", reference="答案：A, B")
    assert parse().reference == "答案：A, B"

    quote = "Reuse of the key with a different payload must be rejected."
    materials = {"S1": {"citation": "Idempotency.pdf（第 2 页）", "text": quote}}
    for question in payload["questions"]:
        question["source_ids"] = ["S1"]
        question["source_evidence"] = [{"source_id": "S1", "quote": quote}]
    item.update(title="幂等键冲突", prompt="HTTP 请求重复使用幂等键但载荷不同，如何处理？",
                reference="拒绝第二次请求。", reference_extension="某些接口可能返回 409 Conflict 或 422。")
    question = parse(materials)
    assert question.reference == "拒绝第二次请求。" and "409" in question.reference_extension
    assert question.source_evidence == ((materials["S1"]["citation"], quote),)
    item["reference"] = "拒绝第二次请求，返回 409 Conflict 或 422。"
    reject("笔记未给出的状态码", materials)
    item["reference"] = question.reference
    item["source_evidence"] = [{"source_id": "S1", "quote": "Return HTTP 409."}]
    reject("引用的文字与笔记原文不符", materials)


def test_bailian_langchain_requests_offline() -> None:
    import httpx

    backoffs = []
    model = BailianReviewer(
        api_key="test-key", model="qwen4-max", base_url="https://example.test/v1",
        timeout=12, _sleep=backoffs.append,
    )
    replies = iter([
        (503, {"error": {"message": "Temporary error"}}),
        (200, question_payload("雅思")),
        (200, {"correct_points": ["说清楚了日常爱好"], "supplement_points": []}),
        (401, {"error": {"message": "Unauthorized"}}),
        (200, {"directions": ["雅思口语 Part 1", "短文阅读", "观点写作"]}),
        (400, {"code": "Arrearage", "message": "Account in arrears"}),
        (403, {"error": {"code": "AllocationQuota.FreeTierOnly", "message": "Quota exhausted"}}),
        (200, question_payload("观点举例")),
        (200, {"cards": [{"title": "abandon", "front": "abandon", "back": "放弃", "card_type": "vocabulary"}]}),
        (200, {"cards": [{"title": "expand", "front": "expand", "back": "扩大", "card_type": "vocabulary"}]}),
    ])
    requests = []

    def send(_client, request, **_options):
        requests.append(request)
        status, body = next(replies)
        if status == 200:
            body = {
                "id": "offline", "object": "chat.completion", "created": 0,
                "model": "qwen4-max",
                "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
                "choices": [{
                    "index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(body)},
                }],
            }
        return httpx.Response(status, json=body, request=request)

    with patch.object(httpx.Client, "send", autospec=True, side_effect=send):
        practice = PracticeService(model)
        assert len(practice.generate_questions("雅思")) == 5
        generated = practice.runs.recent()[0]
        assert generated["usage"] == {"calls": 2, "missing": 1, "input_tokens": 40, "output_tokens": 12}
        assert generated["steps"][0]["usage"] == generated["usage"]
        review = model.review("用英语介绍你的爱好。", "I enjoy reading.", "I like reading.")
        assert review.correct_points == ("说清楚了日常爱好",) and not review.degraded
        try:
            model.review("题", "参考", "答")
        except PracticeError as exc:
            assert not exc.retryable and "401" in str(exc)
        else:
            raise AssertionError("401 应当直接返回失败")
        assert PracticeService(model).suggest_directions("雅思") == (
            "雅思口语 Part 1", "短文阅读", "观点写作",
        )
        for expected in ("账号欠费", "免费额度已用完"):
            try:
                PracticeService(model).suggest_directions("雅思")
            except PracticeError as exc:
                assert expected in str(exc) and not exc.retryable
            else:
                raise AssertionError(f"计费错误应向用户显示：{expected}")
        model.generate_candidate_batch("雅思", review_topics=("观点举例",))
        assert model.draft_flashcards("四六级单词", {})["cards"][0]["card_type"] == "vocabulary"
        assert model.draft_flashcards("四六级单词", {}, vocabulary_only=True)["cards"][0]["front"] == "expand"

    assert len(requests) == 10 and backoffs == [0.8]
    for request in requests:
        assert str(request.url) == "https://example.test/v1/chat/completions"
        assert request.extensions["timeout"]["read"] == 12
        payload = json.loads(request.content)
        assert payload["model"] == "qwen4-max"
        assert payload["response_format"]["type"] == "json_schema"
        assert payload["response_format"]["json_schema"]["strict"] is True
        assert payload["enable_thinking"] is False
    recommendation = json.loads(requests[4].content)
    assert recommendation["response_format"]["json_schema"]["schema"]["required"] == ["directions"]
    personalized = json.loads(requests[7].content)
    assert json.loads(personalized["messages"][-1]["content"]) == {
        "学习目标": "雅思", "需要复习的技能": ["观点举例"],
    }
    flashcards = json.loads(requests[8].content)
    card_schema = flashcards["response_format"]["json_schema"]["schema"]["properties"]["cards"]["items"]
    assert "card_type" in card_schema["required"]
    assert card_schema["properties"]["card_type"]["enum"] == ["qa", "vocabulary"]
    locked = json.loads(requests[9].content)
    locked_card = locked["response_format"]["json_schema"]["schema"]["properties"]["cards"]["items"]
    assert locked_card["properties"]["card_type"]["enum"] == ["vocabulary"]
    assert "只生成单词或短语释义卡" in locked["messages"][0]["content"]
    generate, review = (json.loads(requests[i].content) for i in (1, 2))
    assert generate["response_format"]["json_schema"]["schema"]["required"] == ["questions"]
    assert review["response_format"]["json_schema"]["schema"]["required"] == [
        "correct_points", "improvements", "extension_points",
    ]
    assert generate["max_tokens"] == 4096 and review["max_tokens"] == 900
    assert json.loads(generate["messages"][-1]["content"]) == {"学习目标": "雅思"}
    generation_rules = generate["messages"][0]["content"]
    assert "第一题应是可立即作答的基础练习" in generation_rules
    assert "只有用户明确要了解考试结构" in generation_rules
    assert "I like reading." in review["messages"][-1]["content"]
    assert "认可符合题意的不同表达" in review["messages"][0]["content"]


class FakeGenerator:
    def __init__(self, respond) -> None:
        self.respond = respond
        self.calls = []

    def generate_candidate_batch(self, goal: str) -> str:
        self.calls.append((goal, threading.current_thread().name))
        return self.respond(goal)


def test_generation_workflow_state_and_branches() -> None:
    calls = []

    def generate(goal):
        calls.append(goal)
        if goal == "缺权限":
            raise PracticeError("缺权限", retryable=False)
        if goal == "无效输出":
            return '{"questions": []}'
        return json.dumps(question_payload(goal))

    workflow = build_generation_workflow(generate)
    state = workflow.invoke({"goal": "检查点", "error": {"stage": "generate", "message": "旧错误"}})
    stored = json.loads(json.dumps(state))
    assert stored["goal"] == "检查点" and len(stored["questions"]) == 5
    assert "candidate_json" in stored and "error" not in stored

    failure = workflow.invoke({"goal": "缺权限"})
    assert failure["error"] == {"stage": "generate", "message": "缺权限", "retryable": False}
    assert "candidate_json" not in failure and "questions" not in failure

    invalid = workflow.invoke({"goal": "无效输出"})
    assert invalid["error"]["stage"] == "validate" and invalid["error"]["retryable"]
    assert "questions" not in invalid
    assert calls == ["检查点", "缺权限", "无效输出"]


def test_generation_continues_after_initial_batch() -> None:
    reviewer = FakeReviewer(delay=0)
    release = threading.Event()
    release_refill = threading.Event()
    long_title = "如何设计具备状态持久化、断点恢复和多轮会话隔离能力的 LangGraph 工作流？"
    long_tag = "多轮会话状态持久化与并发隔离机制"

    def respond(goal):
        assert release.wait(5)
        if len(generator.calls) > 1:
            assert release_refill.wait(5)
        payload = question_payload(goal)
        payload["questions"][4]["title"] = long_title
        payload["questions"][4]["tags"] = [long_tag + "设计"]
        return json.dumps(payload)

    generator = FakeGenerator(respond)
    clock = ManualClock()
    root, app = make_app(
        reviewer, generator=generator, builtin=False,
        schedule=ReminderSchedule(clock=clock, choose_seconds=lambda lower, _upper: lower),
    )
    try:
        assert app._tick_job is None
        app._start_from_entry()
        assert app.goal_hint.get()
        app.goal_var.set("  工具调用  ")
        app._start_from_entry()
        app._start_from_entry()
        assert app.round.phase is RoundPhase.GENERATING
        assert app._tick_job is None
        app.ask_button.invoke()
        assert app.practice_window is None
        release.set()
        pump_until(root, lambda: app.round.phase is RoundPhase.READY, what="生成 5 道题")
        assert generator.calls == [("工具调用", "generate-1")]
        assert app.round.remaining == 5 and app._tick_job is not None

        win = submit_answer(app, "先校验工具参数。")
        pump_until(root, lambda: app.reviews_ok == 1, what="生成题的点评")
        assert "AI 出题 · 中等 · 工具调用 · 已点评" in win.kicker_var.get()
        assert reviewer.calls[0]["question"] == "工具调用 的知识点 1 如何解释？"
        assert reviewer.calls[0]["reference"] == win.ref_text.get("1.0", "end-1c") == "参考要点 1"
        win.close()

        clock.seconds += app.schedule.remaining
        pump_until(root, lambda: app.reminder_window is not None, what="生成题提醒")
        app.reminder_window.answer_button.invoke()
        assert "第 2 题 · AI 出题" in app.practice_window.kicker_var.get()
        app.practice_window._on_skip()
        for index in range(3, 6):
            app.ask_button.invoke()
            assert f"第 {index} 题 · AI 出题" in app.practice_window.kicker_var.get()
            if index == 5:
                question = app.practice_window.question
                assert question.title == long_title[:35].rstrip() + "…"
                assert question.tags == ((long_tag + "设计")[:15] + "…",)
                assert question.prompt == "工具调用 的知识点 5 如何解释？"
                assert question.reference == "参考要点 5"
            app.practice_window.close()
        assert app.round.phase is RoundPhase.GENERATING
        assert app.round.remaining == 0 and app._tick_job is None
        pump_until(root, lambda: len(generator.calls) == 2, what="只发起一次补题")
        app.pause_button.invoke()
        release_refill.set()
        pump_until(root, lambda: app.round.remaining == 5, what="补题入缓存")
        assert app.round.phase is RoundPhase.PAUSED and app._tick_job is None
        clock.seconds += 3600
        app.ask_button.invoke()
        assert app.practice_window is None and app.reminder_window is None
        assert len(generator.calls) == 2
        app.pause_button.invoke()
        assert app._tick_job is not None
        clock.seconds += app.schedule.remaining
        pump_until(root, lambda: app.reminder_window is not None, what="继续后提醒第 6 题")
        app.reminder_window.answer_button.invoke()
        assert "第 6 题 · AI 出题" in app.practice_window.kicker_var.get()
        app.practice_window.close()
        assert len(generator.calls) == 2 and app.round.remaining == 4
        assert "缓存待练 4 题" in app.status_var.get()
    finally:
        release.set()
        release_refill.set()
        app._on_root_close()


def test_generation_failure_retry_and_builtin() -> None:
    def respond(goal):
        if len(generator.calls) != 2:
            return '{"questions": []}'
        return json.dumps(question_payload(goal))

    generator = FakeGenerator(respond)
    root, app = make_app(FakeReviewer(), generator=generator, builtin=False)
    try:
        app.goal_var.set("检索")
        app._start_from_entry()
        pump_until(root, lambda: app.round.phase is RoundPhase.FAILED, what="结构校验失败")
        assert app.round.remaining == 0 and app._tick_job is None
        assert "出题失败" in app.status_var.get()
        assert app.retry_generation_button.winfo_manager()
        app.retry_generation_button.invoke()
        pump_until(root, lambda: app.round.phase is RoundPhase.READY, what="重试出题成功")
        assert [goal for goal, _ in generator.calls] == ["检索", "检索"]
        app.goal_var.set("另一个目标")
        app._start_from_entry()
        pump_until(root, lambda: app.round.phase is RoundPhase.FAILED, what="新一轮出题失败")
        app.builtin_button.invoke()
        for question in QUESTIONS:
            app.ask_button.invoke()
            assert app.practice_window.question is question
            app.practice_window.close()
        assert "本轮结束" in app.status_var.get()
    finally:
        app._on_root_close()


def test_refill_failure_keeps_buffer_and_waits_for_retry() -> None:
    def respond(goal):
        if len(generator.calls) == 2:
            return "{}"
        return json.dumps(question_payload(goal))

    generator = FakeGenerator(respond)
    clock = ManualClock()
    root, app = make_app(
        FakeReviewer(), generator=generator, builtin=False,
        schedule=ReminderSchedule(clock=clock, choose_seconds=lambda lower, _upper: lower),
    )
    try:
        app.goal_var.set("检索")
        app._start_from_entry()
        pump_until(root, lambda: app.round.phase is RoundPhase.READY, what="初始题库")
        for _ in range(3):
            app.ask_button.invoke()
            app.practice_window.close()
        pump_until(root, lambda: bool(app.round.error), what="后台补题失败")
        assert app.round.phase is RoundPhase.READY and app.round.remaining == 2
        assert "补题失败" in app.status_var.get()
        clock.seconds += app.schedule.remaining
        pump_until(root, lambda: app.reminder_window is not None, what="缓存仍可提醒")
        app.pause_button.invoke()
        assert app.reminder_window is None and app._tick_job is None
        assert app.round.remaining == 2 and len(generator.calls) == 2

        app.pause_button.invoke()
        for _ in range(2):
            app.ask_button.invoke()
            app.practice_window.close()
        assert app.round.phase is RoundPhase.FAILED
        assert app._tick_job is None and len(generator.calls) == 2
        app.retry_generation_button.invoke()
        pump_until(root, lambda: app.round.phase is RoundPhase.READY, what="手动重试补题")
        assert app.round.remaining == 5 and len(generator.calls) == 3
    finally:
        app._on_root_close()


def test_switching_goal_or_using_builtin_ignores_old_generation() -> None:
    for use_builtin in (False, True):
        release = threading.Event()

        def respond(goal):
            if goal == "旧主题":
                assert release.wait(5)
            return json.dumps(question_payload(goal))

        generator = FakeGenerator(respond)
        root, app = make_app(FakeReviewer(), generator=generator, builtin=False)
        try:
            app.goal_var.set("旧主题")
            app._start_from_entry()
            pump_until(root, lambda: len(generator.calls) == 1, what="旧请求已开始")
            if use_builtin:
                app.builtin_button.invoke()
            else:
                app.goal_var.set("新主题")
                app._start_from_entry()
            pump_until(root, lambda: app.round.phase is RoundPhase.READY, what="当前轮题库可用")
            with patch.object(app.round, "receive_generation", wraps=app.round.receive_generation) as receive:
                release.set()
                pump_until(root, lambda: receive.called, what="旧请求返回")
                assert receive.call_args.args[0].request_id == 1
            app.ask_button.invoke()
            if use_builtin:
                assert app.practice_window.question is QUESTIONS[0]
            else:
                assert app.practice_window.question.tags == ("新主题",)
        finally:
            release.set()
            app._on_root_close()


def test_generation_without_key_uses_builtin_fallback() -> None:
    root, app = make_app(FakeReviewer(), generator=MissingKeyReviewer(), builtin=False)
    try:
        app.goal_var.set("Agent 状态")
        app._start_from_entry()
        pump_until(root, lambda: app.round.phase is RoundPhase.FAILED, what="缺 Key")
        assert "DASHSCOPE_API_KEY" in app.status_var.get()
        assert not app.retry_generation_button.winfo_manager()
        assert app._tick_job is None
        app.builtin_button.invoke()
        app.ask_button.invoke()
        assert app.practice_window.question is QUESTIONS[0]
    finally:
        app._on_root_close()


def test_desktop_uses_local_api() -> None:
    model = FakeModel()
    with local_api(model) as backend:
        root, app = make_app(backend, builtin=False)
        try:
            app.goal_var.set("雅思")
            app._start_from_entry()
            pump_until(root, lambda: app.round.phase is RoundPhase.READY, what="HTTP 出题入队")
            assert model.goals == ["雅思"] and app.round.remaining == 5
            window = submit_answer(app, "I like reading.")
            pump_until(root, lambda: app.reviews_ok == 1, what="HTTP 点评返回")
            assert model.reviews == [(window.question.prompt, window.question.reference, "I like reading.")]
            assert "回答已收到" in window.review_text.get("1.0", "end-1c")
            window.close()
            for _ in range(4):
                app.ask_button.invoke()
                app.practice_window.close()
            pump_until(root, lambda: app.round.remaining == 5, what="HTTP 后台补题入队")
            assert model.goals == ["雅思", "雅思"]
            app.ask_button.invoke()
            assert "第 6 题" in app.practice_window.kicker_var.get()
        finally:
            app._on_root_close()


def test_background_pops_question_after_settings_connection_closes() -> None:
    import httpx

    model = FakeModel()
    clock = ManualClock()
    exit_requested = threading.Event()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "index.html").write_text("<title>PopQuiz</title>", encoding="utf-8")
        store = SettingsStore(folder / "settings.sqlite3")
        history = HistoryStore(folder / "history.sqlite3")
        favorites = FavoriteService(FavoriteStore(folder / "favorites.sqlite3"), folder / "checkpoints.sqlite3")
        scheduler = PracticeScheduler(
            store, PracticeService(model, history).generate_for_settings, clock=clock,
        )
        with local_api(
            model, scheduler=scheduler, web_root=folder, request_exit=exit_requested.set, history=history,
            favorites=favorites,
        ) as backend:
            root = tk.Tk()
            root.withdraw()
            desktop = BackgroundPractice(root, scheduler, backend, exit_requested, history, favorites)
            root.after(0, desktop.poll)
            try:
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    assert browser.get("/").status_code == 200
                    assert browser.get("/v1/settings").status_code == 200
                    enabled = {
                        "goal": "雅思", "min_minutes": 1, "max_minutes": 1,
                        "enabled": True, "focus": "用例子支撑观点",
                    }
                    assert browser.put("/v1/settings", json=enabled).status_code == 200
                # 设置页的客户端已经关闭，桌面仍由后端单调时钟驱动。
                pump_until(root, lambda: scheduler.status().phase == "waiting", what="后台备题")
                assert desktop.window is None and root.state() == "withdrawn"
                interval = scheduler.status().fixed_interval_seconds or 60
                assert scheduler.status().seconds_until_due == interval
                clock.seconds += interval - 1
                assert scheduler.take_due() is None
                clock.seconds += 1
                pump_until(root, lambda: desktop.window is not None, what="关网页后直接弹题")
                window = desktop.window
                assert "雅思" in window.question.prompt and "用例子支撑观点" in window.question.prompt
                assert window.winfo_viewable() and "第 1 题" in window.kicker_var.get()
                star = window.favorite_button
                assert star.cget("text") == "☆"
                assert int(star.cget("borderwidth")) == 0 and str(star.cget("relief")) == "flat"
                with patch("desktop.background.messagebox.askyesno", return_value=False):
                    star.invoke()
                assert star.cget("text") == "☆" and not favorites.store.list()
                with patch("desktop.background.messagebox.askyesno", return_value=True):
                    star.invoke()
                assert star.cget("text") == "★" and not history.list().items
                window.withdraw()
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    status = browser.get("/v1/settings")
                    assert status.json()["answer_window_open"]
                    saved, = browser.get("/v1/settings/favorites").json()["items"]
                    assert saved["question"]["title"] == window.question.title
                    assert browser.post("/v1/settings/show-question").status_code == 204
                pump_until(root, window.winfo_viewable, what="找回被隐藏的答题窗口")
                assert desktop.window is window and scheduler.status().queued == 4
                window.answer.insert("1.0", "I like reading.")
                assert window.open_settings_button.winfo_ismapped()
                with patch("desktop.background.webbrowser.open", return_value=True) as open_browser:
                    window.open_settings_button.invoke()
                    open_browser.assert_called_once_with(backend.base_url)
                with patch("desktop.background.webbrowser.open", return_value=False), patch(
                    "desktop.background.messagebox.showerror",
                ) as show_error:
                    window.open_settings_button.invoke()
                    assert backend.base_url in show_error.call_args.args[1]
                assert desktop.window is window and window.get_answer() == "I like reading."
                assert scheduler.status().phase == "answering" and not history.list().items
                window._on_submit()
                assert window.ref_text.get("1.0", "end-1c") == "参考答案尚在核验。"
                pump_until(root, lambda: not window._review_pending, what="后台弹题可点评")
                assert "回答已收到" in window.review_text.get("1.0", "end-1c")
                assert window.open_settings_button.winfo_ismapped()
                assert window.ref_text.get("1.0", "end-1c") == "参考答案 1"
                assert model.solved == [window.question.prompt]
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    browser.get("/v1/settings").raise_for_status()
                    attempt, = browser.get("/v1/settings/history").json()["items"]
                    assert attempt["id"] == saved["attempt_id"]
                    assert browser.delete(f"/v1/settings/favorites/questions/{attempt['id']}").status_code == 204
                window.event_generate("<FocusIn>")
                root.update()
                assert star.cget("text") == "☆"
                window.close()
                clock.seconds += interval
                pump_until(root, lambda: desktop.window is not None, what="下一题可跳过")
                desktop.window._on_skip()
                for order in range(3, 7):
                    pump_until(root, lambda: scheduler.status().phase == "waiting", what="下一次倒计时已安排")
                    clock.seconds += interval
                    pump_until(root, lambda: desktop.window is not None, what=f"显示第 {order} 道题")
                    assert f"第 {order} 题" in desktop.window.kicker_var.get()
                    desktop.window._on_skip()
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    browser.get("/v1/settings").raise_for_status()
                    records = browser.get("/v1/settings/history").json()["items"]
                    assert [item["state"] for item in records] == ["skipped"] * 5 + ["reviewed"]
                    reviewed = records[-1]
                    assert reviewed["goal"] == "雅思" and reviewed["focus"] == "用例子支撑观点"
                    assert reviewed["answer"] == "I like reading."
                    assert reviewed["review"]["correct_points"] == ["回答已收到"]
                    assert reviewed["review"]["weak_topics"] == ["观点举例"]
                    assert reviewed["review"]["extension_points"] == ["尝试另一种表达"]
                    assert reviewed["review"]["feedback_separated"]
                    browser.put("/v1/settings", json={**enabled, "enabled": False}).raise_for_status()
                clock.seconds += 120
                assert scheduler.status().phase == "paused" and scheduler.take_due() is None
                assert model.goals == ["雅思\n具体练习方向：用例子支撑观点"] * 2
            finally:
                exit_requested.set()
                if desktop.window is not None:
                    desktop.window.close()
                root.destroy()


def test_docker_connection_error_is_not_a_failed_submission() -> None:
    result = _failure_result(1, "failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine")
    assert result.status == "unavailable" and "Docker Desktop" in result.detail
    assert _failure_result(1, "Traceback (most recent call last):\nValueError: invalid input").status == "runtime"
    assert _failure_result(125, "Docker run failed").status == "unavailable"
    missing = _failure_result(125, "docker: Error response from daemon: No such image: python:3.12-slim")
    assert missing.status == "unavailable" and "docker pull python:3.12-slim" in missing.detail


def test_background_python_practice_judges_and_saves_result() -> None:
    import httpx

    model = FakeModel()
    clock = ManualClock()
    stop = threading.Event()
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        history = HistoryStore(folder / "history.db")
        store = SettingsStore(folder / "settings.db")
        scheduler = PracticeScheduler(
            store, PracticeService(model, history).generate_for_settings, clock=clock, choose_seconds=lambda *_: 10,
        )
        with local_api(model, scheduler=scheduler, web_root=folder, request_exit=stop.set, history=history) as backend:
            root = tk.Tk()
            root.withdraw()
            desktop = BackgroundPractice(root, scheduler, backend, stop, history)
            root.after(0, desktop.poll)
            try:
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    browser.get("/v1/settings").raise_for_status()
                    updated = browser.put("/v1/settings", json={
                        "exercise_type": "python_ai", "enabled": True, "goal": "", "focus": "",
                        "code_topic": "lists",
                        "min_minutes": 1, "max_minutes": 1,
                    }).raise_for_status().json()
                    assert updated["settings"]["exercise_type"] == "python_ai"
                assert SettingsStore(store.database).load().exercise_type == "python_ai"
                pump_until(root, lambda: scheduler.status().phase == "waiting", what="内置 Python 备题")
                assert scheduler.status().queued >= 2
                clock.seconds += 10
                pump_until(root, lambda: desktop.window is not None, what="桌面代码题")
                window = desktop.window
                window.geometry("520x470")
                pump(root)
                assert "内置题" in window.kicker_var.get()
                assert window.answer.get("1.0", "end-1c") == window.code_exercise.starter
                assert window.answer.winfo_height() > 70
                assert window.exit_program_button.winfo_ismapped()
                assert window.exit_program_button.winfo_rootx() > window.winfo_rootx() + window.winfo_width() // 2
                start_height = window.answer.winfo_height()
                x, y = window.editor_split.sash_coord(0)
                window.editor_split.sash_place(0, x, y - 30)
                pump(root)
                assert window.answer.winfo_height() > start_height
                window.editor_split.sash_place(0, x, y)
                pump(root)
                assert window.answer.winfo_height() == start_height
                right_edge = window.preview_button.winfo_rootx() + window.preview_button.winfo_width()
                assert right_edge <= window.winfo_rootx() + window.winfo_width()
                window.submit_button.invoke()
                assert window.hint_var.get() == "请先补充函数实现。"
                submitted = "def reminder_gaps(times):\n    return [3, 0, 7]"
                window.answer.delete("1.0", "end")
                window.answer.insert("1.0", submitted)
                for issue, hint in (
                    ("failed to connect to the docker API", "启动 Docker Desktop"),
                    ("docker: No such image: python:3.12-slim", "docker pull python:3.12-slim"),
                ):
                    with patch("backend.app.services.code_judge.PythonSandbox.run", return_value=_failure_result(125, issue)):
                        window.submit_button.invoke()
                        pump_until(root, lambda: not window._code_pending, what="判题环境提示")
                        details = window.preview_text.get("1.0", "end-1c")
                        assert "代码尚未运行" in details and hint in details and "个用例通过" not in details
                        assert history.list().items == ()
                        window.preview_button.invoke()
                        assert window.get_answer() == submitted
                with patch("backend.app.services.code_judge.PythonSandbox.run",
                           return_value=SandboxResult("returned", [3, 0, 7])) as runner:
                    window.run_button.invoke()
                    pump_until(root, lambda: not window._code_pending, what="公开示例判题")
                    assert "实际返回：[3, 0, 7]" in window.preview_text.get("1.0", "end-1c")
                    assert history.list().items == ()
                    window.preview_button.invoke()
                    assert window.get_answer() == submitted
                    window.submit_button.invoke()
                    pump_until(root, lambda: not window._code_pending, what="完整用例判题")
                    assert runner.call_count == 5
                assert window.result_tabs.tab(0, "text") == "判题结果"
                result = window.review_text.get("1.0", "end-1c")
                assert "答案错误" in result and "隐藏用例" in result and not window._review_pending
                def code_feedback(context):
                    assert context["code"] == submitted and context["verdict"] == "wrong"
                    assert context["passed"] == 1 and context["total"] == 4
                    assert len(context["public_examples"]) == 1
                    assert context["public_examples"][0]["actual"] == "[3, 0, 7]"
                    assert set(context) == {"question", "code", "verdict", "passed", "total", "public_examples"}
                    return ReviewResult(correct_points=("当前函数返回固定列表。",),
                                        supplement_points=("计算每对相邻提醒的时间差。",))

                with patch.object(model, "review_code", create=True,
                                  side_effect=[PracticeError("暂时失败"),]) as request:
                    window.code_review_button.invoke()
                    window.code_review_button.invoke()
                    pump_until(root, lambda: not window._review_pending, what="代码点评失败")
                    assert request.call_count == 1
                    assert "暂时失败" in window.code_review_text.get("1.0", "end-1c")
                    assert window.review_text.get("1.0", "end-1c") == result
                    request.side_effect = code_feedback
                    window.code_review_button.invoke()
                    pump_until(root, lambda: not window._review_pending, what="代码点评重试")
                    assert request.call_count == 2
                    assert "计算每对相邻提醒" in window.code_review_text.get("1.0", "end-1c")
                    assert window.review_text.get("1.0", "end-1c") == result
                first_token = window._request_token
                window.continue_editing_button.invoke()
                assert desktop.window is window and window.get_answer() == submitted
                assert window.submit_button.cget("text") == "重新提交"
                window.receive_review(ReviewOutcome(first_token, True, ReviewResult(correct_points=("旧点评",))))
                corrected = window.question.reference
                window.answer.delete("1.0", "end")
                window.answer.insert("1.0", corrected)
                with patch("backend.app.services.code_judge.PythonSandbox.run",
                           side_effect=lambda _name, _code, args, _cancel: SandboxResult(
                               "returned", [b - a for a, b in zip(args[0], args[0][1:])],
                           )) as runner:
                    window.run_button.invoke()
                    pump_until(root, lambda: not window._code_pending, what="修改后运行示例")
                    assert "实际返回：[3, 0, 7]" in window.preview_text.get("1.0", "end-1c")
                    window.preview_button.invoke()
                    window.submit_button.invoke()
                    pump_until(root, lambda: not window._code_pending, what="修改后重新提交")
                    assert runner.call_count == 5
                assert "4/4" in window.review_text.get("1.0", "end-1c")
                with patch.object(model, "review_code", create=True,
                                  return_value=ReviewResult(correct_points=("改正后已通过。",))) as request:
                    window.code_review_button.invoke()
                    pump_until(root, lambda: not window._review_pending, what="重新提交后的点评")
                    assert request.call_args.args[0]["code"] == corrected
                    assert "改正后已通过" in window.code_review_text.get("1.0", "end-1c")
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    browser.get("/v1/settings").raise_for_status()
                    latest, item = browser.get("/v1/settings/history").raise_for_status().json()["items"]
                    assert latest["id"] != item["id"] and latest["question"] == item["question"]
                    assert latest["answer"] == corrected and latest["review"]["code_verdict"] == "通过"
                    assert latest["review"]["correct_points"] == ["改正后已通过。"]
                    assert item["goal"] == CODE_STUDY_GOAL and item["answer"] == submitted
                    assert item["review"]["code_verdict"] == "答案错误"
                    assert item["review"]["supplement_points"] == ["计算每对相邻提醒的时间差。"]
                assert not model.goals and not model.reviews
                assert window.exit_program_button.winfo_ismapped()
                with patch("desktop.practice_window.messagebox.askyesno", return_value=False):
                    window.exit_program_button.invoke()
                assert not stop.is_set() and desktop.window is window
                with patch("desktop.practice_window.messagebox.askyesno", return_value=True):
                    window.exit_program_button.invoke()
                assert stop.is_set()
                pump_until(root, lambda: desktop.window is None, what="确认退出后关闭弹窗")
                clock.seconds += 120
                assert scheduler.take_due() is None
            finally:
                stop.set()
                if desktop.window is not None:
                    desktop.window.close()
                root.destroy()


def test_flashcard_skill_reuses_reminders_favorites_and_history() -> None:
    import httpx
    from backend.app.db.flashcards import FlashcardDeck, FlashcardStore
    from backend.app.db.notes import NoteStore
    from backend.app.services.notes import import_note

    model = FakeModel()
    clock = ManualClock()
    review_now = datetime.now(timezone.utc)
    stop = threading.Event()
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        history = HistoryStore(folder / "history.db")
        favorites = FavoriteService(FavoriteStore(folder / "favorites.db"), folder / "checkpoints.db")
        notes = NoteStore(folder / "notes.db")
        cards = FlashcardStore(folder / "flashcards.db")
        note, _ = import_note(
            notes, "复习笔记.md", "# 检查点\n保存流程状态，可在之后恢复。abandon 表示放弃，expand 表示扩大，maintain 表示维持。",
        )
        import_note(notes, "其他笔记.md", "# 速度\n速度描述位置变化。")
        practice = PracticeService(model, history, notes, cards=cards)
        scheduler = PracticeScheduler(
            SettingsStore(folder / "settings.db"), practice.generate_for_settings,
            clock=clock, history=history, review_clock=lambda: review_now, choose_seconds=lambda *_: 10,
        )
        with local_api(model, scheduler=scheduler, web_root=folder, request_exit=stop.set,
                       history=history, favorites=favorites, notes=notes, cards=cards) as backend:
            root = tk.Tk()
            root.withdraw()
            desktop = BackgroundPractice(root, scheduler, backend, stop, history, favorites, practice)
            root.after(0, desktop.poll)
            try:
                with httpx.Client(base_url=backend.base_url, trust_env=False) as browser:
                    status = browser.get("/v1/settings").raise_for_status().json()
                    assert "flashcard" in {item["id"] for item in status["available_skills"]}
                    path = "/v1/settings/flashcards"
                    assert browser.get(path).json() == {"label": "", "count": 0}
                    assert browser.post(path, json={"topic": "主题", "note_id": note.id}).status_code == 422
                    assert browser.post(path, json={"note_id": "missing"}).status_code == 502

                    def draft(topic, excerpts, *, vocabulary_only=False):
                        if excerpts:
                            assert not topic and list(excerpts) == ["S1"] and excerpts["S1"].name == note.name
                        else:
                            assert topic == "Agent 基础"
                        if vocabulary_only:
                            return {"cards": [
                                {"title": word, "front": word, "back": meaning, "source_id": "S1",
                                 "card_type": "vocabulary"}
                                for word, meaning in (("abandon", "放弃"), ("expand", "扩大"), ("maintain", "维持"))
                            ]}
                        result = [
                            {"title": f"知识点 {i}", "front": f"问题 {i}？", "back": "保存状态。",
                             "source_id": "S1", "card_type": "qa"}
                            for i in range(1, 4)
                        ]
                        if excerpts:
                            result[0] = {"title": "abandon：放弃", "front": "abandon", "back": "放弃",
                                         "source_id": "S1", "card_type": "vocabulary"}
                        return {"cards": result}

                    with patch.object(model, "draft_flashcards", create=True, side_effect=draft) as author:
                        assert browser.post(path, json={"topic": "Agent 基础"}).raise_for_status().json() == {
                            "label": "Agent 基础", "count": 3,
                        }
                        assert not cards.load().cards[0].sources
                        for source in ({"topic": "Agent 基础"}, {"note_id": note.id}):
                            browser.post(path, json={**source, "vocabulary_only": True}).raise_for_status()
                            author.assert_called_with(source.get("topic", ""), ANY, vocabulary_only=True)
                            deck = cards.load()
                            assert len(deck.cards) == 3 and all(card.card_type == "vocabulary" for card in deck.cards)
                            assert all(bool(card.sources) == ("note_id" in source) for card in deck.cards)
                        assert browser.post(path, json={"note_id": note.id}).raise_for_status().json() == {
                            "label": note.name, "count": 3,
                        }
                        assert author.call_count == 4
                    saved_deck = FlashcardStore(folder / "flashcards.db").load()
                    assert saved_deck.cards[0].sources == ("复习笔记.md › 检查点（第 2 行）",)
                    assert saved_deck.cards[0].title == saved_deck.cards[0].prompt == "abandon"
                    assert saved_deck.cards[0].card_type == "vocabulary"
                    mixed = draft("Agent 基础", {})
                    with patch.object(model, "draft_flashcards", create=True, return_value=mixed):
                        for source in ({"topic": "四六级单词"}, {"note_id": note.id}):
                            rejected = browser.post(path, json={**source, "vocabulary_only": True})
                            assert rejected.status_code == 503 and "单词卡" in rejected.text
                            assert cards.load() == saved_deck
                    with patch.object(model, "draft_flashcards", create=True, return_value={"cards": []}):
                        assert browser.post(path, json={"topic": "无效响应"}).status_code == 503
                    invalid_sources = {"cards": [
                        {"title": f"知识点 {i}", "front": f"问题 {i}？", "back": "答案", "source_id": "S99"}
                        for i in range(1, 4)
                    ]}
                    with patch.object(model, "draft_flashcards", create=True, return_value=invalid_sources):
                        assert browser.post(path, json={"note_id": note.id}).status_code == 503
                    assert cards.load() == saved_deck
                    response = browser.put("/v1/settings", json={
                        "exercise_type": "flashcard", "enabled": True, "goal": "", "focus": "",
                        "min_minutes": 1, "max_minutes": 1,
                    })
                    response.raise_for_status()
                pump_until(root, lambda: scheduler.status().phase == "waiting", what="知识卡备题")
                clock.seconds += 10
                pump_until(root, lambda: desktop.window is not None, what="知识卡弹窗")
                window = desktop.window
                assert window.question.kind == "card" and not window.back.winfo_ismapped()
                assert window.question == saved_deck.cards[0]
                assert window.cover.winfo_ismapped() and window.flip_button.cget("text") == "查看释义"
                assert not window.back_text.get("1.0", "end-1c")
                window.flip_button.invoke()
                pump(root)
                assert window.back.winfo_ismapped() and not window.cover.winfo_ismapped()
                revealed = window.back_text.get("1.0", "end-1c")
                assert "放弃" in revealed and saved_deck.cards[0].sources[0] in revealed
                with patch("desktop.background.messagebox.askyesno", return_value=True):
                    window.favorite_button.invoke()
                window.revisit_button.invoke()
                assert desktop.window is None
                item, = history.list().items
                assert item.goal == "知识卡" and item.answer == "需复习" and item.review is None
                assert HistoryStore(history.database).pending_flashcard_reviews() == (item,)
                favorite, = favorites.store.list()
                assert favorite.attempt_id == item.id and favorite.question == item.question
                assert not model.goals and not model.reviews
                assert scheduler.status().phase == "waiting"
                clock.seconds += 10
                pump_until(root, lambda: desktop.window is not None, what="普通知识卡弹窗")
                window = desktop.window
                assert window.question == saved_deck.cards[1]
                assert window.cover is None and window.flip_button.cget("text") == "查看答案"
                window.flip_button.invoke()
                pump(root)
                assert "保存状态" in window.back_text.get("1.0", "end-1c")
                window.close()

                review_now = item.created_at + FLASHCARD_REVIEW_DELAY - timedelta(seconds=1)
                clock.seconds += 10
                pump_until(root, lambda: desktop.window is not None, what="复习尚未到期")
                assert desktop.window.question == saved_deck.cards[2]
                assert "知识卡复习" not in desktop.window.kicker_var.get()
                desktop.window.close()

                # 替换卡组后，仍可从历史取到原卡片。
                cards.save(FlashcardDeck("新卡组", saved_deck.cards[1:]))
                scheduler.refresh_questions(exercise_type="flashcard")
                pump_until(root, lambda: scheduler.status().phase == "waiting", what="新卡组备题")
                review_now = item.created_at + FLASHCARD_REVIEW_DELAY
                clock.seconds += 10
                pump_until(root, lambda: desktop.window is not None, what="到期知识卡优先弹出")
                assert desktop.window.question == item.question
                assert "知识卡复习" in desktop.window.kicker_var.get()
                desktop.window.close()

                clock.seconds += 10
                pump_until(root, lambda: desktop.window is not None, what="关闭复习卡后继续普通练习")
                assert desktop.window.question == saved_deck.cards[1]
                desktop.window.close()

                review_now += FLASHCARD_REVIEW_DELAY
                clock.seconds += 10
                pump_until(root, lambda: desktop.window is not None, what="再次复习")
                assert desktop.window.question == item.question
                desktop.window.flip_button.invoke()
                desktop.window.recalled_button.invoke()
                assert not HistoryStore(history.database).pending_flashcard_reviews()
                assert not model.goals and not model.reviews
            finally:
                stop.set()
                if desktop.window is not None:
                    desktop.window.close()
                root.destroy()


def test_local_model_key() -> None:
    import httpx
    from functools import partial

    with TemporaryDirectory() as folder:
        model = BailianReviewer(api_key="")
        practice = PracticeService(model)
        scheduler = PracticeScheduler(SettingsStore(Path(folder) / "settings.db"), practice.generate_for_settings)
        keys = LocalModelKey(model.base_url, Path(folder))
        if sys.platform == "win32":
            keys._write("offline-test")
            assert keys.read() == "offline-test"
            assert b"offline-test" not in keys._path.read_bytes()
            keys._write("")
            assert keys.read() is None
        save_key = partial(keys.update, practice=practice, scheduler=scheduler)
        with local_api(
            model, scheduler=scheduler, web_root=Path(folder), request_exit=lambda: None,
            practice_service=practice, save_model_key=save_key,
        ) as backend, httpx.Client(base_url=backend.base_url, trust_env=False) as client, patch.object(keys, "_write") as write:
            path = "/v1/settings/model-key"
            payload = {"api_key": "offline-only"}
            assert client.put(path, json=payload).status_code == 403
            client.get("/v1/settings").raise_for_status()
            assert client.put(path, json=payload, headers={"Origin": "https://example.org"}).status_code == 403
            invalid = client.put(path, json={"api_key": "offline-only "})
            assert invalid.status_code == 422 and "offline-only" not in invalid.text
            write.assert_not_called()
            for value in ("offline-only", "offline-replacement"):
                previous = practice._generation_workflow
                assert client.put(path, json={"api_key": value}).status_code == 204
                write.assert_called_with(value)
                assert practice.model.api_key == practice.embedder.api_key == value
                assert practice._generation_workflow is not previous
                status = client.get("/v1/settings/environment").raise_for_status()
                assert value not in status.text and status.json()["model"]["status"] == "untested"
            write.side_effect = PracticeError("模拟写入失败")
            assert client.put(path, json=payload).status_code == 503
            assert practice.model.api_key == "offline-replacement"
            write.side_effect = None
            assert client.put(path, json={"api_key": ""}).status_code == 204
            assert practice.embedder is None and not practice.model.api_key
            assert client.get("/v1/settings/environment").json()["model"]["status"] == "missing_key"


def main() -> None:
    tests = [
        test_parser,
        test_reviewer_selection,
        test_service_isolates_exceptions,
        test_success_flow,
        test_failure_then_retry,
        test_non_retryable_failure_hides_retry,
        test_close_while_in_flight_drops_stale_result,
        test_stale_result_does_not_overwrite_newer_retry,
        test_garbage_model_output_is_shown_not_lost,
        test_single_window_and_countdown_still_work,
        test_window_layout_fits,
        test_choice_widgets_and_answer_preview,
        test_inline_fill_blank_layout,
        test_question_parser,
        test_generation_rejects_incomplete_and_incorrect_calculated_questions,
        test_note_answer_evidence_and_branch_order,
        test_bailian_langchain_requests_offline,
        test_generation_workflow_state_and_branches,
        test_generation_continues_after_initial_batch,
        test_generation_failure_retry_and_builtin,
        test_refill_failure_keeps_buffer_and_waits_for_retry,
        test_switching_goal_or_using_builtin_ignores_old_generation,
        test_generation_without_key_uses_builtin_fallback,
        test_fastapi_routes,
        test_local_api_lifecycle,
        test_desktop_uses_local_api,
        test_web_settings_access_and_persistence,
        test_web_runtime_environment,
        test_shared_accounts_and_device_reminders,
        test_agent_run_log,
        test_model_usage,
        test_fixed_ten_second_test_interval,
        test_local_model_key,
        test_history_filters_delete_and_reload,
        test_knowledge_profile,
        test_adaptive_practice,
        test_daily_plan,
        test_notes_import_retrieval_and_citations,
        test_word_and_pdf_import_retrieval,
        test_verify_each_sourced_answer_before_enqueuing,
        test_incomplete_note_explanation_uses_targeted_repair,
        test_notes_rank_body_ahead_of_attribution,
        test_optional_hybrid_notes_caches_vectors_and_falls_back,
        test_favorites_resume_cancel_and_replay,
        test_memory_guides_next_batch_for_matching_direction,
        test_model_selects_one_scoped_learning_tool,
        test_question_audit_roles_and_verdicts,
        test_question_audit_stops_on_solver_failure,
        test_practice_review_routes_only_conflicts_to_arbitration,
        test_question_validity_precedes_answer_comparison,
        test_local_review_routes,
        test_quick_choice_routes,
        test_open_answer_uses_rubric_without_reference_or_arbitration,
        test_background_pops_question_after_settings_connection_closes,
        test_background_python_practice_judges_and_saves_result,
        test_docker_connection_error_is_not_a_failed_submission,
        test_checked_ai_code_questions_and_builtin_fallback,
        test_flashcard_skill_reuses_reminders_favorites_and_history,
    ]
    gc_was_enabled = gc.isenabled()
    # update() 驱动的测试窗口无法接收后台线程触发的 Tk 对象析构。
    gc.disable()
    try:
        for test in tests:
            test()
            gc.collect()
            print(f"  ok  {test.__name__}")
    finally:
        if gc_was_enabled:
            gc.enable()
    print("SMOKE TEST OK")


if __name__ == "__main__":
    main()
