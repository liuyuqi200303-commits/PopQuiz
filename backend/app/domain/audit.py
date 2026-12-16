"""单题审核的结果。"""

from dataclasses import dataclass
from typing import Literal

from .models import Question

Verdict = Literal["pass", "revise", "manual_review"]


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
