"""统一文本练习判分。仅把题干和候选参考传入独立核验子图。"""

from typing import Callable, TypedDict

from backend.app.domain.models import ReviewResult
from backend.app.domain.objective_answers import compare_answers
from backend.app.services.run_log import record_route, step
from backend.app.domain.routing import RoutingDecision
from backend.app.services.routing_policy import select_route


class ReviewInput(TypedDict):
    prompt: str
    reference: str
    answer: str
    assessment_mode: str
    verify_reference: bool
    rubric: tuple[str, ...]
    tags: tuple[str, ...]


class ReviewState(ReviewInput, total=False):
    decision: RoutingDecision
    escalate: bool
    result: ReviewResult


def build_review_workflow(
    grade: Callable[[str, str, str, tuple[str, ...]], ReviewResult],
    verify: Callable[[str, str], dict],
    quick: Callable[[str], str | None],
    rubric: Callable[[str, str, str, tuple[str, ...]], ReviewResult],
    direct: Callable[[str, str, str], ReviewResult],
):
    from langgraph.graph import END, START, StateGraph

    def route(state: ReviewState) -> dict:
        decision = select_route(state["prompt"], state["assessment_mode"], state["verify_reference"])
        return {"decision": record_route(decision)}

    def local(state: ReviewState) -> dict:
        return {"result": grade(state["prompt"], state["decision"].computed_answer, state["answer"], state["tags"])}

    def quick_check(state: ReviewState) -> dict:
        prompt, reference = state["prompt"], state["reference"]
        with step("词义单选轻量核验", role="solver") as event:
            choice = quick(prompt)
            outcome = compare_answers(prompt, reference, choice) if choice else "uncertain"
            event.outcome = outcome
            if outcome != "agree":
                reason = "答案冲突" if outcome == "conflict" else "无法确定唯一答案"
                event.detail = f"{reason}，升级完整核验"
                decision = RoutingDecision("verify", event.detail)
                return {"escalate": True, "decision": record_route(decision)}
            event.detail = "答案一致，直接判分"
        return {"escalate": False, "result": grade(prompt, reference, state["answer"], state["tags"])}

    def verified(state: ReviewState) -> dict:
        check = verify(state["prompt"], state["reference"])
        if not check.get("verified_reference"):
            return {"result": ReviewResult(confirmation_reason=check["confirmation_reason"])}
        return {"result": grade(state["prompt"], check["verified_reference"], state["answer"], state["tags"])}

    def open_answer(state: ReviewState) -> dict:
        return {"result": rubric(state["prompt"], state["reference"], state["answer"], state["rubric"])}

    def direct_answer(state: ReviewState) -> dict:
        return {"result": direct(state["prompt"], state["reference"], state["answer"])}

    def abstain(state: ReviewState) -> dict:
        return {"result": ReviewResult(confirmation_reason=state["decision"].reason)}

    branches = {"local": local, "verify": verified, "rubric": open_answer, "direct": direct_answer, "abstain": abstain}
    graph = StateGraph(ReviewState, input_schema=ReviewInput)
    graph.add_node("router", route)
    graph.add_edge(START, "router")
    for name, node in branches.items():
        graph.add_node(name, node)
        graph.add_edge(name, END)
    graph.add_node("quick", quick_check)
    graph.add_conditional_edges("router", lambda state: state["decision"].route, [*branches, "quick"])
    graph.add_conditional_edges("quick", lambda state: state["escalate"], {True: "verify", False: END})
    return graph.compile()
