"""单题审核的结果。"""

from dataclasses import dataclass
from typing import Literal

from .models import Question

Verdict = Literal["pass", "revise", "manual_review"]


@dataclass(frozen=True)
class IndependentSolution:
    answer: str
    question_valid: bool
    has_unique_answer: bool
    reason: str

    @property
    def block_reason(self) -> str:
        # 模型原始解释可能泄露候选答案，弹窗和运行记录只使用固定摘要。
        if not self.question_valid:
            return "题目可能存在歧义或条件不足，本题暂不判断正误。"
        if not self.has_unique_answer:
            return "无法确定唯一的正确答案或选项组合，本题暂不判断正误。"
        return ""


@dataclass(frozen=True)
class AuditDecision:
    verdict: Verdict
    reason: str
    accepted_answer: Literal["reference", "independent", "neither"] = "neither"


@dataclass(frozen=True)
class AuditResult:
    question: Question
    independent_answer: str
    decision: AuditDecision
