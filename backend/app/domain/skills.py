"""Web、后台和桌面共用的练习技能描述。"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class SkillSpec:
    id: str
    label: str
    presentation: Literal["question", "code", "card"]
    needs_direction: bool = True
    uses_notes: bool = False
    instruction: str = ""
    history_goal: str = ""


SKILLS = {
    skill.id: skill for skill in (
        SkillSpec("standard", "主题练习", "question", uses_notes=True),
        SkillSpec("python_ai", "Python 代码题", "code", needs_direction=False,
                  instruction="每批尝试生成一道代码题并通过 Docker 验证。生成或验证失败时使用内置题。",
                  history_goal="Python 代码练习"),
        SkillSpec("flashcard", "知识卡", "card", needs_direction=False,
                  instruction="先回想，再查看答案或释义。标记「需复习」的卡片至少间隔 10 分钟，再随提醒优先弹出。",
                  history_goal="知识卡"),
    )
}


def normalize_skill_id(skill_id: str) -> str:
    """将旧版内置代码题设置映射到合并后的代码题。"""
    return "python_ai" if skill_id == "python" else skill_id
