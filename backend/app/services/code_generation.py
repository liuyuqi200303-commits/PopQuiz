"""校验 AI 候选题，并在隔离环境中交叉验证用例。"""

import ast
import json
import re
from threading import Event
from uuid import uuid4
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from backend.app.domain.code_bank import CodeCase, CodeExercise
from backend.app.domain.models import PracticeError, Question
from .code_judge import judge_exercise
from .run_log import step


class CodeAuthor(Protocol):
    def draft_code_question(self, goal: str) -> str: ...

    def solve_code_question(self, title: str, prompt: str, signature: str) -> str: ...


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=36)
    prompt: str = Field(min_length=1, max_length=900)
    signature: str = Field(min_length=1, max_length=100)
    reference_code: str = Field(min_length=1, max_length=3000)
    cases_json: str = Field(min_length=1, max_length=3000)


def _require_function(code: str, name: str) -> None:
    if not 0 < len(code) <= 3000:
        raise ValueError("函数实现超长或为空")
    functions = ast.parse(code).body
    if not any(isinstance(node, ast.FunctionDef) and node.name == name for node in functions):
        raise ValueError("缺少指定函数")


def generate_checked_code(author: CodeAuthor, goal: str) -> CodeExercise:
    try:
        with step("生成代码题", role="author"):
            draft = Candidate.model_validate_json(author.draft_code_question(goal))
        match = re.fullmatch(r"def ([a-zA-Z_]\w*)\(([a-zA-Z_]\w*(?:, [a-zA-Z_]\w*){0,2})\):", draft.signature)
        if match is None:
            raise ValueError("函数签名格式错误")
        name, params = match.groups()
        ast.parse(draft.signature + "\n    pass")
        cases = json.loads(draft.cases_json)
        if not isinstance(cases, list) or len(cases) != 4:
            raise ValueError("需要 4 个用例")
        records = []
        inputs = set()
        for case in cases:
            if not isinstance(case, dict) or set(case) != {"args", "expected"}:
                raise ValueError("用例结构错误")
            args = case["args"]
            if not isinstance(args, list) or len(args) != len(params.split(", ")):
                raise ValueError("用例参数数量错误")
            inputs.add(json.dumps(args, sort_keys=True, allow_nan=False))
            json.dumps(case["expected"], allow_nan=False)
            records.append(CodeCase(tuple(args), case["expected"]))
        if len(inputs) != len(records):
            raise ValueError("用例输入重复")
        _require_function(draft.reference_code, name)
        exercise = CodeExercise(
            Question(draft.title, draft.prompt, draft.reference_code, ("Python",), "基础",
                     code_id=f"ai-{uuid4().hex}"),
            draft.signature, tuple(records[:1]), tuple(records[1:]),
        )
        with step("独立解题", role="solver"):
            independent = author.solve_code_question(draft.title, draft.prompt, draft.signature)
            _require_function(independent, name)
    except (ValueError, SyntaxError, RecursionError) as exc:
        raise PracticeError("候选代码题格式校验失败。", retryable=False) from exc

    cancel = Event()
    with step("Docker 验证参考解与独立解"):
        for source in (exercise.question.reference, independent):
            if judge_exercise(exercise, source, True, cancel).status != "passed":
                raise PracticeError("参考解或独立解未通过全部用例。", retryable=False)
    hardcoded = f"{exercise.signature}\n    return {exercise.examples[0].expected!r}"
    mutation = judge_exercise(exercise, hardcoded, True, cancel)
    if mutation.status != "wrong" or mutation.cases[0].status != "passed" or not any(
        case.status == "wrong" for case in mutation.cases[1:]
    ):
        raise PracticeError("隐藏用例未能区分写死示例的实现。", retryable=False)
    return exercise
