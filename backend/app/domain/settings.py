"""用户保存的桌面练习配置。"""

from dataclasses import dataclass
from .skills import SKILLS, SkillSpec

MAX_INTERVAL_MINUTES = 120
MAX_FOCUS_LENGTH = 80
DEFAULT_DAILY_MINUTES = 15


@dataclass(frozen=True)
class PracticeSettings:
    goal: str = ""
    min_minutes: int = 5
    max_minutes: int = 15
    enabled: bool = False
    focus: str = ""
    hybrid_retrieval: bool = False
    exercise_type: str = "standard"
    code_topic: str = "random"
    daily_minutes: int = DEFAULT_DAILY_MINUTES

    @property
    def skill(self) -> SkillSpec:
        return SKILLS.get(self.exercise_type, SKILLS["standard"])

    @property
    def has_direction(self) -> bool:
        return not self.skill.needs_direction or bool(self.focus)

    @property
    def generation_goal(self) -> str:
        return f"{self.goal}\n具体练习方向：{self.focus}" if self.focus else self.goal
