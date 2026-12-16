"""用固定用例判定 Python 函数的返回值。"""

from dataclasses import dataclass
import json
from threading import Event

from backend.app.domain.code_bank import CODE_EXERCISES, CodeCase, CodeExercise
from backend.app.integrations.python_sandbox import PythonSandbox


@dataclass(frozen=True)
class CaseResult:
    status: str
    case: CodeCase | None = None
    actual: object = None
    detail: str = ""


@dataclass(frozen=True)
class JudgeResult:
    status: str
    cases: tuple[CaseResult, ...]
    total: int


def judge_code(code_id: str, source: str, submit: bool, cancel: Event, sandbox: PythonSandbox | None = None) -> JudgeResult:
    return judge_exercise(CODE_EXERCISES[code_id], source, submit, cancel, sandbox)


def judge_exercise(
    exercise: CodeExercise, source: str, submit: bool, cancel: Event, sandbox: PythonSandbox | None = None,
) -> JudgeResult:
    function = exercise.signature.split("(", 1)[0].removeprefix("def ")
    runner = sandbox if sandbox is not None else PythonSandbox()
    tests = exercise.examples + (exercise.hidden if submit else ())
    results = []
    for index, case in enumerate(tests):
        result = runner.run(function, source, case.args, cancel)
        status = result.status
        if status == "returned":
            same = json.dumps(result.value, sort_keys=True) == json.dumps(case.expected, sort_keys=True)
            status = "passed" if same else "wrong"
        public = index < len(exercise.examples)
        results.append(CaseResult(
            status, case if public else None, result.value if public else None,
            result.detail if public or status in {"unavailable", "cancelled"} else "",
        ))
        if status in {"unavailable", "cancelled"}:
            break
    verdict = next((item.status for item in results if item.status in {"unavailable", "cancelled"}), None)
    verdict = verdict or next((item.status for item in results if item.status != "passed"), "passed")
    return JudgeResult(verdict, tuple(results), len(tests))
