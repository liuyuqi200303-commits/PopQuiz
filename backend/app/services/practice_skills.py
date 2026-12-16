"""练习技能从已保存的设置准备一批可排队的题。"""

from dataclasses import dataclass
from typing import Callable

from backend.app.domain.models import Question
from backend.app.domain.settings import PracticeSettings
from backend.app.domain.skills import SKILLS, SkillSpec


@dataclass(frozen=True)
class PracticeSkill:
    spec: SkillSpec
    prepare: Callable[[PracticeSettings], tuple[Question, ...]]


_CARDS = (
    Question("状态与流程", "在一个多步骤工作流里，状态用来保存什么？",
             "状态记录流程各步骤都可能读取或更新的数据，例如原始请求、已经得到的结果和待处理错误。",
             ("Agent 基础",), "基础", kind="card"),
    Question("工具调用", "模型提出工具调用请求之后，谁负责执行工具？",
             "应用负责校验工具名、参数和权限，再执行已开放的工具，并把工具结果交回模型。",
             ("工具调用",), "基础", kind="card"),
    Question("检索增强生成", "以笔记出题为例，RAG 里的检索发生在哪一步？",
             "生成前先检索与学习方向相关的笔记片段，再把选中的片段作为出题依据交给模型。",
             ("RAG",), "基础", kind="card"),
)


def register_skills(generate_topic, generate_python, load_cards) -> dict[str, PracticeSkill]:
    sources = {
        "standard": generate_topic,
        "python_ai": generate_python,
        "flashcard": lambda _settings: load_cards() or _CARDS,
    }
    return {key: PracticeSkill(SKILLS[key], source) for key, source in sources.items()}
