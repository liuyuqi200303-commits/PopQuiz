"""只有题干本身足够计算答案时才跳过独立解题。"""

from backend.app.domain.choices import parse_choice_question
from backend.app.domain.objective_answers import computed_arithmetic_answer
from backend.app.domain.routing import RoutingDecision
from backend.app.domain.vector_questions import computed_vector_options


def select_route(prompt: str, assessment_mode: str, verify_reference: bool) -> RoutingDecision:
    if assessment_mode == "open":
        return RoutingDecision("rubric", "按开放题评分标准点评")
    if not verify_reference:
        return RoutingDecision("direct", "沿用直接点评请求")

    try:
        value = computed_arithmetic_answer(prompt)
    except ValueError:
        return RoutingDecision("abstain", "算式无效，暂不判断正误。")
    if value is not None:
        return RoutingDecision("local", "本地计算单步算式", str(value))

    choice = parse_choice_question(prompt)
    if choice:
        keys = computed_vector_options(choice)
        if keys is not None:
            if not keys or (not choice.multiple and len(keys) != 1):
                return RoutingDecision("abstain", "向量题的正确选项数量不符合题型，暂不判断正误。")
            return RoutingDecision("local", "本地计算向量关系", ", ".join(keys))
    return RoutingDecision("verify", "独立核验参考答案")
