"""出题、独立解题和裁决的单题审核演示。"""

from typing import Callable, NotRequired, TypedDict

from backend.app.domain.audit import AuditDecision, IndependentSolution
from backend.app.domain.models import PracticeError, Question


class AuditState(TypedDict):
    goal: str
    question: NotRequired[Question]
    independent_answer: NotRequired[str]
    decision: NotRequired[AuditDecision]


def build_question_audit(
    generate: Callable[[str], tuple[Question, ...]],
    solve: Callable[[str], IndependentSolution],
    judge: Callable[[str, str, str], AuditDecision],
):
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise PracticeError("缺少 LangGraph 依赖，请安装 backend/requirements.txt。", retryable=False) from exc

    def author(state: AuditState) -> dict:
        questions = generate(state["goal"])
        if not questions:
            raise PracticeError("没有生成可审核的题目，请重试。")
        return {"question": questions[0]}

    def independent_solver(state: AuditState) -> dict:
        # 通过参数隔离信息，独立解题角色只收到题干。
        solution = solve(state["question"].prompt)
        if solution.block_reason:
            return {"independent_answer": solution.answer,
                    "decision": AuditDecision("manual_review", solution.block_reason)}
        return {"independent_answer": solution.answer}

    def arbiter(state: AuditState) -> dict:
        question = state["question"]
        return {"decision": judge(question.prompt, question.reference, state["independent_answer"])}

    return (
        StateGraph(AuditState)
        .add_node("author", author)
        .add_node("independent_solver", independent_solver)
        .add_node("arbiter", arbiter)
        .add_edge(START, "author")
        .add_edge("author", "independent_solver")
        .add_conditional_edges("independent_solver", lambda state: END if "decision" in state else "arbiter")
        .add_edge("arbiter", END)
        .compile()
    )
