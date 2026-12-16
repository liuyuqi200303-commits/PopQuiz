"""点评请求的后台执行层。

职责很窄：
1. 每个请求开一个 daemon 线程，绝不阻塞 Tk 主线程；
2. 结果（成功 / 失败）一律塞进 queue.Queue；
3. UI 线程用 root.after 定时 drain()，自己决定还要不要这个结果。

"关窗后收到旧结果"不在这里处理——这里只保证结果能安全回传，
是否采用由界面按 request_id 判定（见 quiz_app.QuizApp._handle_outcome）。
"""

from __future__ import annotations

import queue
import logging
import threading
from dataclasses import dataclass
from typing import Callable

from backend.app.domain.models import PracticeError, Question, ReviewResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReviewOutcome:
    request_id: int
    ok: bool
    result: ReviewResult | None = None
    error: str = ""
    retryable: bool = True


class ReviewService:
    def __init__(self, reviewer) -> None:
        self._reviewer = reviewer
        self._queue: queue.Queue[ReviewOutcome] = queue.Queue()
        self._closed = False
        self._lock = threading.Lock()
        self._live = 0

    @property
    def live_requests(self) -> int:
        return self._live

    def submit(
        self, request_id: int, question_prompt: str, reference: str, answer: str,
        *, on_outcome: Callable[[ReviewOutcome], None] | None = None,
        practice_question: Question | None = None,
    ) -> None:
        """启动后台点评。重复调用会开多个线程，调用方要自己防抖。"""
        def request() -> ReviewResult:
            if practice_question is None:
                return self._reviewer.review(question_prompt, reference, answer)
            return self._reviewer.review_for_practice(practice_question, answer)

        self.submit_job(request_id, request, on_outcome=on_outcome)

    def submit_job(
        self, request_id: int, request: Callable[[], ReviewResult],
        *, on_outcome: Callable[[ReviewOutcome], None] | None = None,
    ) -> None:
        with self._lock:
            if self._closed:
                return
            self._live += 1
        thread = threading.Thread(
            target=self._run,
            args=(request_id, request, on_outcome),
            name=f"review-{request_id}",
            daemon=True,
        )
        thread.start()

    def _run(
        self, request_id: int, request: Callable[[], ReviewResult],
        on_outcome: Callable[[ReviewOutcome], None] | None,
    ) -> None:
        outcome: ReviewOutcome
        try:
            result = request()
            outcome = ReviewOutcome(request_id=request_id, ok=True, result=result)
        except PracticeError as exc:
            outcome = ReviewOutcome(
                request_id=request_id, ok=False, error=str(exc), retryable=exc.retryable
            )
        except Exception as exc:  # 兜底：线程里任何异常都不能静默吞掉
            outcome = ReviewOutcome(
                request_id=request_id,
                ok=False,
                error=f"点评线程异常：{type(exc).__name__}: {exc}",
                retryable=True,
            )
        finally:
            with self._lock:
                self._live -= 1
        if on_outcome is not None:
            try:
                on_outcome(outcome)
            except Exception:
                logger.exception("无法更新学习记录的点评")
        # 关窗后的结果也照样入队，由 UI 侧丢弃并计数，避免线程内碰 Tk 对象
        self._queue.put(outcome)

    def drain(self) -> list[ReviewOutcome]:
        """非阻塞取出所有已完成的结果。只能在 Tk 主线程调用。"""
        items: list[ReviewOutcome] = []
        while True:
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def shutdown(self) -> None:
        """退出程序时调用；之后提交的请求直接忽略。"""
        with self._lock:
            self._closed = True
