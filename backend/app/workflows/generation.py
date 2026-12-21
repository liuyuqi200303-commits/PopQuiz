"""用 LangGraph 编排候选题生成与校验。"""

from __future__ import annotations

from dataclasses import asdict
from typing import Callable, Literal, NotRequired, TypedDict


from backend.app.domain.history import LearningTools, PracticeTarget
from backend.app.domain.models import PracticeError
from backend.app.domain.notes import EvidenceIssues, NoteExcerpt, SourceMaterial
from backend.app.services.question_validation import inspect_note_candidates, parse_questions, validate_note_repairs
from backend.app.services.run_log import step


class GenerationError(TypedDict):
    stage: Literal["generate", "validate", "verify_evidence", "repair_evidence"]
    message: str
    retryable: bool


class GenerationInput(TypedDict):
    goal: str
    history_goal: NotRequired[str]
    history_focus: NotRequired[str]
    hybrid_retrieval: NotRequired[bool]


class GenerationUpdate(TypedDict, total=False):
    targets: list[PracticeTarget]
    candidate_json: str
    candidates: list[dict]
    questions: list[dict]
    error: GenerationError
    citations: dict[str, SourceMaterial]
    incomplete_references: EvidenceIssues
    repair_issues: EvidenceIssues


class GenerationState(GenerationInput, GenerationUpdate):
    """汇总初始请求以及出题、校验与依据核验节点写入的字段。"""


def _validate_candidates(state: GenerationState, *, can_repair: bool = False) -> GenerationUpdate:
    citations = state.get("citations")
    try:
        with step("校验候选题"):
            if citations and can_repair:
                questions, incomplete = inspect_note_candidates(state["candidate_json"], citations)
            else:
                questions, incomplete = parse_questions(state["candidate_json"], citations), {}
    except PracticeError as exc:
        return {"error": {"stage": "validate", "message": str(exc), "retryable": exc.retryable}}
    serialized = [asdict(question) for question in questions]
    if citations:
        return {"candidates": serialized, "incomplete_references": incomplete}
    return {"questions": serialized, "incomplete_references": incomplete}


def _after_generation(state: GenerationState) -> Literal["failed", "validate"]:
    return "failed" if "error" in state else "validate"


def build_generation_workflow(
    generate_candidate_batch: Callable[..., str],
    bind_learning_tools: Callable[[str, str], LearningTools] | None = None,
    search_notes: Callable[[str, str, bool], tuple[NoteExcerpt, ...]] | None = None,
    verify_sourced_answers: Callable[[dict[int, dict]], EvidenceIssues] | None = None,
    repair_sourced_answers: Callable[[dict[int, dict], EvidenceIssues, dict[str, SourceMaterial]], dict[int, dict]] | None = None,
    *,
    planner: Callable[[str, str], list[PracticeTarget]] | None = None,
):
    """生成候选题，并在引用笔记时核验依据和定向修复一次。"""
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise PracticeError(
            "缺少 LangGraph 依赖，请在项目虚拟环境中安装 backend/requirements.txt。",
            retryable=False,
        ) from exc

    def plan(state: GenerationState) -> GenerationUpdate:
        goal, focus = state.get("history_goal"), state.get("history_focus")
        return {"targets": planner(goal, focus) if planner and goal and focus else []}

    def generate(state: GenerationState) -> GenerationUpdate:
        try:
            goal, focus = state.get("history_goal"), state.get("history_focus")
            options = {}
            if state.get("targets"):
                options["targets"] = state["targets"]
            if bind_learning_tools is not None and goal and focus:
                options["learning_tools"] = bind_learning_tools(goal, focus)
            excerpts = search_notes(goal, focus, state.get("hybrid_retrieval", False)) if search_notes and goal and focus else ()
            sources = {f"S{number}": excerpt for number, excerpt in enumerate(excerpts, start=1)}
            if sources:
                options["note_sources"] = sources
            with step("生成候选题", role="author"):
                batch = generate_candidate_batch(state["goal"], **options)
            return {
                "candidate_json": batch,
                "citations": {key: {"citation": excerpt.citation, "text": excerpt.text} for key, excerpt in sources.items()},
            }
        except PracticeError as exc:
            return {"error": {"stage": "generate", "message": str(exc), "retryable": exc.retryable}}

    def after_validation(state: GenerationState) -> Literal["finish", "verify_evidence"]:
        return "verify_evidence" if "candidates" in state and "error" not in state else "finish"

    def verify_evidence(state: GenerationState, *, repaired: bool = False) -> GenerationUpdate:
        candidates = state["candidates"]
        try:
            if verify_sourced_answers is None:
                raise PracticeError("当前模型未接入笔记依据核验。", retryable=False)
            incomplete = state.get("incomplete_references", {})
            selected = ({number: candidates[number - 1] for number in state["repair_issues"]} if repaired
                        else {number: question for number, question in enumerate(candidates, start=1)
                              if number not in incomplete})
            issues = {}
            if selected:
                with step("复核笔记依据" if repaired else "核验笔记依据") as event:
                    issues = verify_sourced_answers(selected)
                    event.detail = f"核验 {len(selected)} 题，发现 {len(issues)} 题有问题"
            if not repaired:
                issues = {**incomplete, **issues}
            if not issues:
                return {"questions": candidates}
            if repaired or repair_sourced_answers is None:
                number = min(issues)
                suffix = "修复后仍缺少笔记依据" if repaired else "有结论缺少笔记依据"
                raise PracticeError(f"第 {number} 题{suffix}（{issues[number][0]}），请重新生成。")
            return {"repair_issues": issues}
        except PracticeError as exc:
            return {"error": {"stage": "verify_evidence", "message": str(exc), "retryable": exc.retryable}}

    def repair_evidence(state: GenerationState) -> GenerationUpdate:
        issues = state["repair_issues"]
        incomplete = set(state.get("incomplete_references", {}))
        selected = {number: {**state["candidates"][number - 1], "preserve_completed_answer": number in incomplete}
                    for number in issues}
        try:
            if repair_sourced_answers is None:
                raise PracticeError("当前模型未接入笔记依据修复。", retryable=False)
            with step("定向修复与校验") as event:
                event.detail = f"修复 {len(selected)} 题"
                repairs = repair_sourced_answers(selected, issues, state["citations"])
                repaired = validate_note_repairs(state["candidate_json"], state["citations"], repairs, set(issues),
                                                 incomplete=incomplete)
            return {"candidates": [asdict(question) for question in repaired]}
        except PracticeError as exc:
            return {"error": {"stage": "repair_evidence", "message": str(exc), "retryable": exc.retryable}}

    return (
        StateGraph(GenerationState, input_schema=GenerationInput)
        .add_node("plan", plan)
        .add_node("generate", generate)
        .add_node("validate", lambda state: _validate_candidates(state, can_repair=repair_sourced_answers is not None))
        .add_node("verify_evidence", verify_evidence)
        .add_node("repair_evidence", repair_evidence)
        .add_node("recheck_evidence", lambda state: verify_evidence(state, repaired=True))
        .add_edge(START, "plan")
        .add_edge("plan", "generate")
        .add_conditional_edges("generate", _after_generation, {"failed": END, "validate": "validate"})
        .add_conditional_edges("validate", after_validation, {"finish": END, "verify_evidence": "verify_evidence"})
        .add_conditional_edges("verify_evidence", lambda state: "repair_issues" in state and "error" not in state,
                               {True: "repair_evidence", False: END})
        .add_conditional_edges("repair_evidence", lambda state: "error" not in state,
                               {True: "recheck_evidence", False: END})
        .add_edge("recheck_evidence", END)
        .compile()
    )
