"""判分路由决策。只有本地计算可以提供替代参考答案。"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RoutingDecision:
    route: Literal["local", "quick", "verify", "rubric", "direct", "abstain"]
    reason: str
    computed_answer: str = ""
