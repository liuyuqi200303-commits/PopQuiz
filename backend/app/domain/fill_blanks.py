"""识别填空位置，并按相同的顺序解析参考答案、独立解答和桌面作答。"""

import re
import unicodedata
from dataclasses import dataclass

_UNDERSCORE = re.compile(r"(?<![a-zA-Z0-9_])_{2,}(?![a-zA-Z0-9_])|＿{2,}")
_EMPTY_BRACKETS = re.compile(r"[（(][ \t　]*[）)]|\[[ \t　]*\]|【[ \t　]*】")
_FILL_INSTRUCTION = re.compile(r"填空|(?:填写|补全|补写)(?:空白|空格)|fill in (?:the )?blanks?", re.IGNORECASE)
_ANSWER_PREFIX = re.compile(r"^(?:最终答案|正确答案|答案|answer)\s*[:：]\s*", re.IGNORECASE)
_NUMBERED = re.compile(r"第\s*(\d+)\s*空\s*[:：]\s*(.+)")
_SEPARATOR = re.compile(r"[,，;；、\n]|\s+和\s+")
_WORD_FORM = re.compile(r"复数|过去式|过去分词|现在分词|第三人称单数|plural|past tense", re.I)
_EXACT = re.compile(r"关键字|关键词拼写|保留字|(?<!不)区分大小写|精确匹配|keyword|case[- ]sensitive", re.I)


def split_fill_blanks(prompt: str, *, title: str = "") -> tuple[str, ...]:
    segments = _UNDERSCORE.split(prompt)
    if len(segments) == 1 and _FILL_INSTRUCTION.search(f"{title} {prompt}"):
        segments = _EMPTY_BRACKETS.split(prompt)
    return tuple(segments) if len(segments) > 1 else ()


@dataclass(frozen=True)
class FillAnswer:
    values: tuple[str, ...]
    exact: bool


def parse_fill_answer(prompt: str, count: int, answer: str) -> FillAnswer | None:
    """按题干顺序读取答案。编号缺失、重复或空位数量不符时不推测。"""
    text = _ANSWER_PREFIX.sub("", answer.strip())
    text = re.split(r"(?:\n|。)\s*(?:解析|理由|说明)\s*[:：]", text, maxsplit=1)[0]
    parts = _SEPARATOR.split(text) if count > 1 else [text]
    if len(parts) != count:
        return None

    numbered = bool(_NUMBERED.fullmatch(parts[0].strip()))
    exact = bool(_EXACT.search(prompt))
    ignore_case = bool(_WORD_FORM.search(prompt) and not exact)
    values = []
    for index, part in enumerate(parts, 1):
        value = part.strip()
        marker = _NUMBERED.fullmatch(value)
        if numbered:
            if not marker or marker[1] != str(index):
                return None
            value = marker[2]
        elif marker:
            return None
        # NFC 保留单位中的上标和代码中的大小写，例如 m/s² 与 m/s2。
        value = unicodedata.normalize("NFC", value).strip().removesuffix("。").strip()
        if len(value) >= 2 and value.startswith("`") and value.endswith("`"):
            value = value[1:-1].strip()
        if not value or value in {"未填写", "___"} or "\n" in value:
            return None
        values.append(value.casefold() if ignore_case else value)
    # 固定词形只接受单个词，不能把带解释或多个候选的整句当成标准答案。
    if (exact or ignore_case) and any(not re.fullmatch(r"[\w'-]+", value) for value in values):
        return None
    return FillAnswer(tuple(values), exact=exact or ignore_case)
