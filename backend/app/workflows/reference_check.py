"""用证据明确的比较规则决定是否进入裁决。"""

from typing import Callable, TypedDict

from backend.app.domain.audit import AuditDecision
from backend.app.domain.models import PracticeError
from backend.app.domain.objective_answers import Comparison, compare_answers

class ReferenceUpdate(TypedDict, total=False):
    independent_answer: str
    comparison: Comparison
    verified_reference: str
    confirmation_reason: str


class ReferenceState(ReferenceUpdate):
    prompt: str
    reference: str


def build_reference_check(
    solve: Callable[[str], str], judge: Callable[[str, str, str], AuditDecision],
):
    """独立求解后比较答案，仅在可确认的冲突下调用裁决。"""
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise PracticeError("缺少 LangGraph 依赖，请安装 backend/requirements.txt。", retryable=False) from exc

    def independent_solver(state: ReferenceState) -> ReferenceUpdate:
        return {"independent_answer": solve(state["prompt"])}

    def compare(state: ReferenceState) -> ReferenceUpdate:
        outcome = compare_answers(state["prompt"], state["reference"], state["independent_answer"])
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
        decision = judge(state["prompt"], state["reference"], state["independent_answer"])
        if decision.verdict != "manual_review":
            if decision.accepted_answer == "reference":
                return {"verified_reference": state["reference"]}
            if decision.accepted_answer == "independent":
                return {"verified_reference": state["independent_answer"]}
        return {"confirmation_reason": "参考答案核验暂未得出结论，本题暂不判断正误。"}

    return (
        StateGraph(ReferenceState)
        .add_node("independent_solver", independent_solver)
        .add_node("compare", compare)
        .add_node("arbitrate", arbitrate)
        .add_edge(START, "independent_solver")
        .add_edge("independent_solver", "compare")
        .add_conditional_edges("compare", after_comparison, {"agree": END, "conflict": "arbitrate", "uncertain": END})
        .add_edge("arbitrate", END)
        .compile()
    )
