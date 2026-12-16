"""对题干明确提供向量的先后关系选择题计算正确选项。"""

import re
import unicodedata

from .choices import ChoiceQuestion

_INTEGER = r"[+-]?[0-9]{1,8}"
_VECTORS = re.compile(rf"([A-Z])\s*=\s*\(\s*({_INTEGER}(?:\s*,\s*{_INTEGER}){{1,11}})\s*\)")
_STEM = re.compile(
    r"(?:(?:比较|判定)规则\s*:\s*(?:若|如果)\s*A\s*的每个分量都(?:小于或等于|≤)\s*B\s*,\s*"
    r"且至少(?:有)?一项严格小于\s*,\s*则\s*A\s*(?:对应事件)?先于\s*B\s*[。;]\s*)?"
    r"(?:现有|已知|给定)(?:[两二三四五六七八2-8]个)?(?:事件)?向量\s*:\s*"
    r"(?P<vectors>.+?)[。;]\s*"
    r"(?:下列|以下)(?:关于(?:向量|事件)?(?:的)?(?:先后关系|因果关系|并发关系)的)?"
    r"(?:说法|选项|关系)?(?:是)?(?:哪[些一项]+(?:说法|选项)?(?:是)?正确|正确的(?:是|有))\s*"
    r"[?。:]?\s*(?:\(\s*(?:单选|多选)(?:题)?\s*\))?\s*[:。?]?"
)
_RELATION = re.compile(r"([A-Z])\s*(先于|晚于)\s*([A-Z])")
_CONCURRENT = re.compile(r"([A-Z])\s*(?:与|和)\s*([A-Z])\s*并发")


def _before(left: tuple[int, ...], right: tuple[int, ...]) -> bool:
    return left != right and all(a <= b for a, b in zip(left, right, strict=True))


def computed_vector_options(choice: ChoiceQuestion) -> tuple[str, ...] | None:
    stem = unicodedata.normalize("NFKC", choice.stem).strip()
    matched = _STEM.fullmatch(stem)
    if not matched:
        return None
    declarations = matched["vectors"]
    pairs = _VECTORS.findall(declarations)
    if not 2 <= len(pairs) <= 8 or not re.fullmatch(r"[\s,、;和与]*", _VECTORS.sub("", declarations)):
        return None
    vectors = {name: tuple(int(part) for part in raw.split(",")) for name, raw in pairs}
    if len(vectors) != len(pairs) or len({len(vector) for vector in vectors.values()}) != 1:
        return None

    correct = []
    for key, label in choice.options:
        label = unicodedata.normalize("NFKC", label).strip().rstrip(".。")
        ordered = _RELATION.fullmatch(label)
        concurrent = _CONCURRENT.fullmatch(label)
        if ordered:
            first, relation, second = ordered.groups()
        elif concurrent:
            first, second = concurrent.groups()
        else:
            return None
        if first not in vectors or second not in vectors:
            return None
        left, right = vectors[first], vectors[second]
        if ordered and (_before(left, right) if relation == "先于" else _before(right, left)):
            correct.append(key)
        elif concurrent and not (left == right or _before(left, right) or _before(right, left)):
            correct.append(key)
    return tuple(correct)
