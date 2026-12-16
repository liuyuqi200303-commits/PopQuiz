"""后台出题。Tk 主线程轮询结果队列。"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass

from backend.app.domain.models import PracticeError, Question


@dataclass(frozen=True)
class GenerationOutcome:
    request_id: int
    questions: tuple[Question, ...] = ()
    error: str = ""
    retryable: bool = True


class GenerationService:
    def __init__(self, generator) -> None:
        self._generator = generator
        self._results: queue.Queue[GenerationOutcome] = queue.Queue()

    def submit(self, request_id: int, goal: str) -> None:
        threading.Thread(
            target=self._run,
            args=(request_id, goal),
            name=f"generate-{request_id}",
            daemon=True,
        ).start()

    def _run(self, request_id: int, goal: str) -> None:
        try:
            outcome = GenerationOutcome(request_id, self._generator.generate_questions(goal))
        except PracticeError as exc:
            outcome = GenerationOutcome(request_id, error=str(exc), retryable=exc.retryable)
        except Exception as exc:
            outcome = GenerationOutcome(request_id, error=f"出题异常（{type(exc).__name__}）")
        self._results.put(outcome)

    def drain(self) -> list[GenerationOutcome]:
        outcomes = []
        while True:
            try:
                outcomes.append(self._results.get_nowait())
            except queue.Empty:
                return outcomes
