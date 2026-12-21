"""按可用时间、当前画像和当日提交生成建议，不更改桌面调度。"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from math import ceil

from backend.app.db.history import HistoryStore
from backend.app.domain.models import GENERATED_QUESTION_COUNT
from backend.app.domain.settings import PracticeSettings
from backend.app.services.adaptive_practice import plan_targets
from backend.app.services.knowledge_profile import normalize_topic

MINUTES_PER_QUESTION = 3


@dataclass(frozen=True)
class PlanItem:
    topic: str
    difficulty: str
    count: int


@dataclass(frozen=True)
class DailyPlan:
    day: date
    goal: str
    focus: str
    daily_minutes: int
    target: int
    submitted: int
    remaining_review: list[PlanItem]
    remaining_general: int


def daily_plan(store: HistoryStore, settings: PracticeSettings, day: date) -> DailyPlan | None:
    goal, focus = settings.goal, settings.focus
    if settings.exercise_type != "standard" or not goal or not focus:
        return None

    # 分别转换两个本地零点，避免假定每个自然日都恰好 24 小时。
    start = datetime.combine(day, time.min).astimezone()
    end = datetime.combine(day + timedelta(days=1), time.min).astimezone()
    submissions = store.submitted_topics(goal, focus, start, end)
    target = settings.daily_minutes // MINUTES_PER_QUESTION
    remaining = max(0, target - len(submissions))
    targets = plan_targets(store, goal, focus) if remaining else []

    # 按现有出题配额分配，短计划优先保留一个重点。相同主题可有不同难度。
    review: list[tuple[str, str]] = []
    for index in range(ceil(target * len(targets) / GENERATED_QUESTION_COUNT)):
        item = targets[index % len(targets)]
        review.append((item["topic"], item["difficulty"]))

    # 计划最多涉及两个知识点。先处理只能匹配其中一个的提交，忽略无关标签。
    topics = {topic.casefold() for topic, _ in review}
    candidates = [topics & {normalize_topic(tag).casefold() for tag in tags} for tags in submissions]
    for labels in sorted(candidates, key=len):
        for slot in review:
            if slot[0].casefold() in labels:
                review.remove(slot)
                break
    review = review[:remaining]
    items = [PlanItem(topic, difficulty, count) for (topic, difficulty), count in Counter(review).items()]
    return DailyPlan(day, goal, focus, settings.daily_minutes, target, len(submissions),
                     items, remaining - len(review))
