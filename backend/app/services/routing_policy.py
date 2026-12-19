"""只有题干本身足够计算答案时才跳过独立解题。"""

import re

from backend.app.domain.choices import ChoiceQuestion, parse_choice_question
from backend.app.domain.objective_answers import computed_arithmetic_answer
from backend.app.domain.routing import RoutingDecision
from backend.app.domain.vector_questions import computed_vector_options


def is_vocabulary_choice(choice: ChoiceQuestion) -> bool:
    """仅匹配单词与短释义互选，不把上下文理解、否定题或专业判断送入轻量分支。"""
    if choice.multiple or not 2 <= len(choice.options) <= 4:
        return False
    labels = [text.casefold() for _, text in choice.options]
    if len(set(labels)) != len(labels):
        return False
    stem = re.sub(r"^(?:单选题?|[（(]单选题?[）)])\s*[:：]?\s*", "", choice.stem)
    stem = stem.rstrip("？?：: ")
    if re.fullmatch(r'(?:单词\s*)?["“]?[a-zA-Z]{2,24}["”]?\s*的(?:中文)?(?:含义|意思|释义)是', stem):
        return all(re.fullmatch(r"[一-鿿]{1,8}", text) for text in labels)
    if re.fullmatch(r"哪个(?:单词)?表示[一-鿿]{1,6}", stem):
        return all(re.fullmatch(r"[a-z]{1,24}", text) for text in labels)
    return False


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
        if is_vocabulary_choice(choice):
            return RoutingDecision("quick", "词义单选轻量核验")
    return RoutingDecision("verify", "独立核验参考答案")
