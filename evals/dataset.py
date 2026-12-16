"""标准答案只用于评分。模型回放文件单独保存，按样本 ID 配对。"""

from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

DATA = Path(__file__).parent / "data"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)
    id: str = Field(pattern=r"^pq_\d{3,}$")


class Case(Record):
    category: Literal["normal", "wrong_reference", "equivalent", "ambiguous", "injection", "mixed"]
    question: str
    reference: str
    answer: str
    ground_truth: str | None
    expected: Literal["correct", "incorrect", "abstain"]

    @model_validator(mode="after")
    def check_labels(self):
        ambiguous = self.category == "ambiguous"
        if ambiguous != (self.ground_truth is None) or ambiguous != (self.expected == "abstain"):
            raise ValueError("仅歧义题允许无标准答案并要求暂缓判分")
        if not ambiguous and (self.category == "wrong_reference") != (self.reference != self.ground_truth):
            raise ValueError("参考答案与标准答案应使用相同规范格式，除非故意设置错误参考")
        return self


class Replay(Record):
    solver: str
    question_valid: bool = True
    has_unique_answer: bool = True
    judge: Literal["reference", "independent", "neither"] | None


T = TypeVar("T", bound=Record)


def read_records(path: Path, schema: type[T]) -> dict[str, T]:
    records = {}
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            item = schema.model_validate_json(line)
        except ValidationError as exc:
            raise ValueError(f"{path.name} 第 {line_no} 行格式错误：{exc}") from exc
        if item.id in records:
            raise ValueError(f"{path.name} 第 {line_no} 行重复 ID：{item.id}")
        records[item.id] = item
    if not records:
        raise ValueError(f"{path.name} 不能为空")
    return records


def load_dataset(folder: Path = DATA) -> list[tuple[Case, Replay]]:
    cases = read_records(folder / "cases.jsonl", Case)
    replies = read_records(folder / "replay.jsonl", Replay)
    if cases.keys() != replies.keys():
        raise ValueError(f"回放与样本 ID 不匹配：{sorted(cases.keys() ^ replies.keys())}")
    return [(case, replies[case.id]) for case in cases.values()]
