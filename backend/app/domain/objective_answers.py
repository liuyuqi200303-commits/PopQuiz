"""客观题参考答案核验与本地判分共用的答案格式。"""

from fractions import Fraction
from operator import add, mul, sub, truediv
import re
from typing import Callable, Literal
import unicodedata

from .choices import MULTIPLE_CHOICE, OPTION_MARKER, parse_choice_question, selected_letters
from .fill_blanks import FillAnswer, parse_fill_answer, split_fill_blanks

Comparison = Literal["agree", "conflict", "uncertain"]
AnswerKey = Fraction | str | frozenset[str] | bool | FillAnswer
_NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_ARITHMETIC = re.compile(
    rf"(?:计算|求值|calculate)\s*[:：]?\s*({_NUMBER})\s*([+\-*/×÷])\s*({_NUMBER})\s*[=。？?.]*",
    re.IGNORECASE,
)
_FRACTION = re.compile(rf"({_NUMBER})(?:\s*/\s*({_NUMBER}))?")
_OPERATORS = {"+": add, "-": sub, "*": mul, "×": mul, "/": truediv, "÷": truediv}
_LEADING_CHOICE = re.compile(
    r"^(?:(?:我?选(?:择|项)?|option)\s*)?"
    r"(?:\(\s*([A-H])\s*\)|([A-H])(?=$|[\s.、):(]))",
    re.IGNORECASE,
)


def _final_line(answer: str) -> str:
    if not answer.strip():
        return ""
    line = unicodedata.normalize("NFKC", answer).strip().splitlines()[0].strip("* ")
    line = re.split(r"\s*(?:[。;]\s*)?(?:解析|理由|原因)\s*:", line, maxsplit=1)[0]
    return re.sub(
        r"^(?:(?:最终答案|正确答案|正确选项|答案)\s*(?::|是)|(?:the )?answer\s*(?::|is\b))\s*",
        "", line, flags=re.IGNORECASE,
    ).strip(" *。")


def _option_text(value: str) -> str:
    return " ".join(value.strip(" .。;；*\t\n").casefold().split())


def _number(answer: str) -> Fraction | None:
    match = _FRACTION.fullmatch(_final_line(answer))
    if match:
        numerator, denominator = match.groups()
        divisor = Fraction(denominator) if denominator is not None else Fraction(1)
        if divisor:
            return Fraction(numerator) / divisor
    return None


def computed_arithmetic_answer(prompt: str) -> Fraction | None:
    match = _ARITHMETIC.fullmatch(unicodedata.normalize("NFKC", prompt).strip())
    if not match:
        return None
    left, operator, right = match.groups()
    try:
        return _OPERATORS[operator](Fraction(left), Fraction(right))
    except ZeroDivisionError as exc:
        raise ValueError("算式中的除数不能为零") from exc


def _choice(value: str, options: dict[str, str]) -> str | None:
    value = value.strip("* ")
    suffix = re.fullmatch(r"(.+?)\s*\(([A-H])\)", value, re.IGNORECASE)
    if suffix:
        label, letter = suffix.groups()
        key = letter.upper()
        return key if options.get(key) == _option_text(label) else None
    match = _LEADING_CHOICE.match(value)
    if match:
        key = (match.group(1) or match.group(2)).upper()
        detail = value[match.end():].lstrip(" .、):")
        label = _option_text(detail)
        parenthesized = _option_text(detail[1:-1]) if detail.startswith("(") and detail.endswith(")") else None
        if key in options and (not label or options[key] in (label, parenthesized)):
            return key
        return None
    matches = [key for key, label in options.items() if label == _option_text(value)]
    return matches[0] if len(matches) == 1 else None


def objective_answer_parser(prompt: str, *, title: str = "") -> Callable[[str], AnswerKey | None] | None:
    """返回规则可判题型的规范化函数。无法识别题型时返回 None。"""
    prompt = unicodedata.normalize("NFKC", prompt).strip()
    if _ARITHMETIC.fullmatch(prompt):
        return _number
    choice = parse_choice_question(prompt, title=title)
    if choice:
        options = {key: _option_text(label) for key, label in choice.options}
        parser = selected_letters if choice.multiple else _choice
        return lambda answer: parser(_final_line(answer), options)
    blanks = split_fill_blanks(prompt, title=title)
    if blanks:
        return lambda answer: parse_fill_answer(prompt, len(blanks) - 1, answer)
    if not OPTION_MARKER.search(prompt) and re.match(
        r"^(?:判断题|判断\s*:|true or false)", prompt, re.IGNORECASE,
    ):
        labels = {"正确": True, "对": True, "true": True, "错误": False, "错": False, "false": False}
        return lambda answer: labels.get(_final_line(answer).strip(".").casefold())
    return None


def compare_answers(prompt: str, reference: str, independent_answer: str) -> Comparison:
    parser = objective_answer_parser(prompt)
    if parser:
        first, second = map(parser, (reference, independent_answer))
        if first is None or second is None:
            return "uncertain"
        if first == second:
            return "agree"
        if isinstance(first, FillAnswer) and not first.exact:
            return "uncertain"
        return "conflict"

    prompt = unicodedata.normalize("NFKC", prompt).strip()
    if MULTIPLE_CHOICE.search(prompt) or OPTION_MARKER.search(prompt):
        return "uncertain"
    if reference.strip() and reference.strip() == independent_answer.strip():
        return "agree"
    if re.match(r"^(?:(?:单选|单项选择)(?:题)?\s*:|choose one\b)", prompt, re.IGNORECASE):
        left, right = map(_final_line, (reference, independent_answer))
        if all(re.fullmatch(r"[A-D]", value, re.IGNORECASE) for value in (left, right)):
            return "agree" if left.upper() == right.upper() else "conflict"
    return "uncertain"
