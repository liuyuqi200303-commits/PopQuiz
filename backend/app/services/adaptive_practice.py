"""为一批主题练习分配至多两个复习位，不额外调用模型。"""

from backend.app.db.history import HistoryStore
from backend.app.domain.history import PracticeTarget
from backend.app.domain.models import QUESTION_TAG_LENGTH, Question
from backend.app.services.knowledge_profile import knowledge_profile, normalize_topic


def plan_targets(store: HistoryStore, goal: str, focus: str) -> list[PracticeTarget]:
    if not goal or not focus:
        return []
    profile = knowledge_profile(store, goal, focus)
    eligible = [
        item for item in profile.topics
        if item.mastery != "insufficient" and len(item.topic) <= QUESTION_TAG_LENGTH
        and item.topic.isprintable()
    ]
    if not eligible:
        return []

    # 同一等级先补下滑项，再比较近期正确率。稳定同分时保留最近练习顺序。
    rank = {"weak": 0, "developing": 1, "proficient": 2}
    eligible.sort(key=lambda item: (rank[item.mastery], item.trend != "down", item.recent_accuracy))
    first = eligible[0]
    if first.mastery == "weak":
        second = eligible[1] if len(eligible) > 1 and eligible[1].mastery == "weak" else first
        return [
            {"topic": first.topic, "difficulty": "基础"},
            {"topic": second.topic, "difficulty": "中等" if second.trend == "up" else "基础"},
        ]
    difficulty = "进阶" if first.mastery == "proficient" and first.trend != "down" else "中等"
    return [{"topic": first.topic, "difficulty": difficulty}]


def matched_targets(targets: list[PracticeTarget], questions: tuple[Question, ...]) -> int:
    """按标签与难度统计命中，一个多标签题最多占一个复习位。"""
    matches = [
        {index for index, question in enumerate(questions)
         if target["difficulty"] == question.difficulty
         and any(normalize_topic(tag).casefold() == target["topic"].casefold() for tag in question.tags)}
        for target in targets
    ]
    # 最多两个目标，只有两个目标仅命中同一道题时需要消除重复。
    return min(sum(bool(group) for group in matches), len(set().union(*matches)))
