"""用证据明确的比较规则决定是否进入裁决。"""

from typing import Callable, TypedDict

from backend.app.domain.audit import AuditDecision, IndependentSolution
from backend.app.domain.models import PracticeError
from backend.app.domain.objective_answers import Comparison, compare_answers
from backend.app.services.run_log import step

class ReferenceUpdate(TypedDict, total=False):
    independent_answer: str
    question_valid: bool
    has_unique_answer: bool
    comparison: Comparison
    verified_reference: str
    confirmation_reason: str


class ReferenceState(ReferenceUpdate):
    prompt: str
    reference: str


def build_reference_check(
    solve: Callable[[str], IndependentSolution], judge: Callable[[str, str, str], AuditDecision],
):
    """独立求解后比较答案，仅在可确认的冲突下调用裁决。"""
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise PracticeError("缺少 LangGraph 依赖，请安装 backend/requirements.txt。", retryable=False) from exc

    def independent_solver(state: ReferenceState) -> ReferenceUpdate:
        with step("独立解题", role="solver") as event:
            solution = solve(state["prompt"])
            event.detail = solution.block_reason or "题目有效，答案唯一"
            return {
                "independent_answer": solution.answer,
                "question_valid": solution.question_valid,
                "has_unique_answer": solution.has_unique_answer,
                "confirmation_reason": solution.block_reason,
            }

    def can_compare(state: ReferenceState) -> bool:
        return state["question_valid"] and state["has_unique_answer"]

    def compare(state: ReferenceState) -> ReferenceUpdate:
        with step("比较答案", role="comparison") as event:
            outcome = compare_answers(state["prompt"], state["reference"], state["independent_answer"])
            event.outcome = outcome
            event.detail = {
                "agree": "答案一致，跳过裁决",
                "conflict": "答案冲突，进入裁决",
                "uncertain": "无法确认等价性，跳过裁决",
            }[outcome]
        if outcome == "agree":
            return {"comparison": outcome, "verified_reference": state["reference"]}
        if outcome == "uncertain":
            return {
                "comparison": outcome,
                "confirmation_reason": "暂时无法核实两种答案是否等价，本题暂不判断正误。",
            }
        return {"comparison": outcome}

    def after_comparison(state: ReferenceState) -> Comparison:
        return state["comparison"]

    def arbitrate(state: ReferenceState) -> ReferenceUpdate:
        with step("裁决", role="judge") as event:
            decision = judge(state["prompt"], state["reference"], state["independent_answer"])
            if decision.verdict != "manual_review" and decision.accepted_answer in ("reference", "independent"):
                event.outcome = "resolved"
                if decision.accepted_answer == "reference":
                    event.detail = "采用参考答案"
                    return {"verified_reference": state["reference"]}
                event.detail = "采用独立解答"
                return {"verified_reference": state["independent_answer"]}
            event.outcome = "unresolved"
            event.detail = "未得出结论"
        return {"confirmation_reason": "参考答案核验暂未得出结论，本题暂不判断正误。"}

    return (
        StateGraph(ReferenceState)
        .add_node("independent_solver", independent_solver)
        .add_node("compare", compare)
        .add_node("arbitrate", arbitrate)
        .add_edge(START, "independent_solver")
        .add_conditional_edges("independent_solver", can_compare, {True: "compare", False: END})
        .add_conditional_edges("compare", after_comparison, {"agree": END, "conflict": "arbitrate", "uncertain": END})
        .add_edge("arbitrate", END)
        .compile()
    )
