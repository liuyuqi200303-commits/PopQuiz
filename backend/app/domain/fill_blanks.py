"""识别题干中可以直接作答的填空位置。"""

import re

_UNDERSCORE = re.compile(r"(?<![a-zA-Z0-9_])_{2,}(?![a-zA-Z0-9_])|＿{2,}")
_EMPTY_BRACKETS = re.compile(r"[（(][ \t　]*[）)]|\[[ \t　]*\]|【[ \t　]*】")
_FILL_INSTRUCTION = re.compile(r"填空|(?:填写|补全|补写)(?:空白|空格)|fill in (?:the )?blanks?", re.IGNORECASE)


def split_fill_blanks(prompt: str, *, title: str = "") -> tuple[str, ...]:
    segments = _UNDERSCORE.split(prompt)
    if len(segments) == 1 and _FILL_INSTRUCTION.search(f"{title} {prompt}"):
        segments = _EMPTY_BRACKETS.split(prompt)
    return tuple(segments) if len(segments) > 1 else ()
