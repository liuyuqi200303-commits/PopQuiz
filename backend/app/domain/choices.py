"""解析题干中的字母选项，供作答界面和答案核验共用。"""

from dataclasses import dataclass
import re
import unicodedata

LETTERS = "ABCDEFGH"
OPTION_MARKER = re.compile(
    r"(?<![A-Za-z0-9])(?:[（(]\s*([A-HＡ-Ｈ])\s*[）)]|([A-HＡ-Ｈ])[ \t]*[.．、:：)）])\s*"
)
MULTIPLE_CHOICE = re.compile(
    r"多选|不定项|(?:选出|选择)(?:所有|全部|多项)|(?:select|choose) all|multiple answers|more than one",
    re.IGNORECASE,
)
_SINGLE_ONLY = re.compile(r"单选|单项选择|(?:最符合|最接近|正确)的?一项|(?:choose|select) (?:only )?one", re.IGNORECASE)
_CHOICE_INSTRUCTION = re.compile(
    r"选出|选择|哪[一个几]|(?:以下|下列).{0,18}(?:正确|错误)|which (?:one|option|of the following)"
    r"|(?:choose|select|pick) (?:the|one|all|an?)\b",
    re.IGNORECASE,
)
_CHOICE_HEADER = re.compile(r"^\s*[（(\[]?\s*(?:单选|多选|单项选择|不定项|选择题|choose one|select all)", re.IGNORECASE)


def declares_choice_question(prompt: str, *, title: str = "") -> bool:
    return bool(_CHOICE_HEADER.match(prompt) or _CHOICE_HEADER.match(title))


@dataclass(frozen=True)
class ChoiceQuestion:
    stem: str
    options: tuple[tuple[str, str], ...]
    multiple: bool


def parse_choice_question(prompt: str, *, title: str = "") -> ChoiceQuestion | None:
    markers = list(OPTION_MARKER.finditer(prompt))
    keys = [unicodedata.normalize("NFKC", match.group(1) or match.group(2)) for match in markers]
    if len(keys) < 2 or "".join(keys) != LETTERS[:len(keys)]:
        return None
    stem = prompt[:markers[0].start()].strip()
    if not stem:
        return None
    instruction = f"{title} {stem}"
    multiple = bool(MULTIPLE_CHOICE.search(instruction))
    if multiple and _SINGLE_ONLY.search(instruction):
        return None
    if not (multiple or _SINGLE_ONLY.search(instruction) or _CHOICE_INSTRUCTION.search(instruction)):
        return None
    options = tuple(
        (key, prompt[marker.end():end].strip())
        for key, marker, end in zip(keys, markers, [mark.start() for mark in markers[1:]] + [len(prompt)])
    )
    if any(not label for _, label in options):
        return None
    return ChoiceQuestion(stem, options, multiple)


def selected_letters(value: str, options: dict[str, str]) -> frozenset[str] | None:
    """只接受明确的字母序列，例如 AC、A、C 或 A and C。"""
    value = re.sub(r"^(?:(?:我?选(?:择|项)?|options?)\s*)", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\band\b|以及|和|与", ",", value.strip("* .。"), flags=re.IGNORECASE)
    value = re.sub(r"\(\s*([A-H])\s*\)", r"\1", value, flags=re.IGNORECASE)
    value = re.sub(r"[\s,，、;；/]+", "", value).upper()
    if not value or any(letter not in options for letter in value) or len(set(value)) != len(value):
        return None
    return frozenset(value)
