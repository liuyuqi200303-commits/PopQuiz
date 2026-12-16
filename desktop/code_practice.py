"""后台运行代码题，并为练习窗口整理判题结果。"""

from dataclasses import dataclass
import json
from queue import Empty, Queue
from threading import Event, Thread

from backend.app.api.schemas import CodeFeedbackRequest, PublicCodeResult
from backend.app.domain.code_bank import CodeExercise
from backend.app.services.code_judge import JudgeResult, judge_exercise

_VERDICTS = {
    "passed": "通过", "wrong": "答案错误", "runtime": "运行错误", "output": "输出超限",
    "timeout": "运行超时", "limit": "资源超限", "unavailable": "判题环境不可用", "cancelled": "已取消",
}


class CodeJudgeJob:
    """在后台线程运行一次判题，由窗口轮询结果。"""

    def __init__(self, exercise: CodeExercise, source: str, *, submit: bool) -> None:
        self._cancel = Event()
        self._results: Queue[JudgeResult] = Queue()
        Thread(target=self._run, args=(exercise, source, submit), daemon=True).start()

    def _run(self, exercise: CodeExercise, source: str, submit: bool) -> None:
        try:
            result = judge_exercise(exercise, source, submit, self._cancel)
        except Exception:
            result = JudgeResult("unavailable", (), 0)
        self._results.put(result)

    def take_result(self) -> JudgeResult | None:
        try:
            return self._results.get_nowait()
        except Empty:
            return None

    def cancel(self) -> None:
        self._cancel.set()


@dataclass(frozen=True)
class CodeResultView:
    verdict: str
    text: str
    feedback: CodeFeedbackRequest | None = None


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _arguments(args: tuple) -> str:
    return ", ".join(_json(value) for value in args)


def code_prompt(prompt: str, exercise: CodeExercise) -> str:
    case = exercise.examples[0]
    return f"{prompt}\n\n{exercise.signature}\n示例输入：{_arguments(case.args)}\n预期返回：{_json(case.expected)}"


def present_code_result(
    question: str, source: str, result: JudgeResult, *, submit: bool,
) -> CodeResultView:
    verdict = _VERDICTS[result.status]
    if result.status == "unavailable":
        details = [item.detail for item in result.cases if item.status == "unavailable" and item.detail]
        summary = "判题环境未就绪，代码尚未运行。" if len(result.cases) <= 1 else "判题环境中断，本次判题未完成。"
        return CodeResultView(verdict, "\n\n".join([summary, *(details or ["请在 PopQuiz 设置页重新检查运行环境。"])]))

    passed = sum(case.status == "passed" for case in result.cases)
    lines = [f"{verdict} · {passed}/{result.total} 个用例通过"]
    for number, item in enumerate(result.cases, start=1):
        status = _VERDICTS[item.status]
        if item.case is not None:
            lines.extend(("", f"公开示例 {number} · {status}", f"输入：{_arguments(item.case.args)}",
                          f"预期返回：{_json(item.case.expected)}"))
            if item.status in {"passed", "wrong"}:
                lines.append(f"实际返回：{_json(item.actual)}")
        else:
            lines.append(f"隐藏用例 · {status}")
        if item.detail:
            lines.append(item.detail)
    feedback = None
    if submit and result.status != "cancelled":
        feedback = CodeFeedbackRequest(
            question=question, code=source, verdict=result.status, passed=passed, total=result.total,
            public_examples=[
                PublicCodeResult(
                    status=item.status, inputs=_arguments(item.case.args)[:2000], expected=_json(item.case.expected)[:2000],
                    actual=_json(item.actual)[:2000] if item.status in {"passed", "wrong"} else None,
                )
                for item in result.cases if item.case is not None
            ],
        )
    return CodeResultView(verdict, "\n".join(lines), feedback)
