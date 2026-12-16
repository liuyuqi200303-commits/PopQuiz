"""从近期的同方向点评中提取反复出现的薄弱点。"""

from collections import Counter
from datetime import datetime, timedelta, timezone
import unicodedata

from backend.app.db.history import HistoryStore
from backend.app.domain.history import LearningTools
from backend.app.domain.models import QUESTION_TITLE_LENGTH, ReviewResult
from .run_log import step

LOOKBACK_DAYS = 30
REVIEW_LIMIT = 20
REVIEW_QUESTION_LIMIT = 2
RECENT_MISTAKE_LIMIT = 3


def _has_correction(review: ReviewResult) -> bool:
    return bool(
        review.feedback_separated and review.supplement_points
        and not review.degraded and not review.confirmation_reason
    )


def _skill_labels(review: ReviewResult) -> dict[str, str]:
    labels: dict[str, str] = {}
    for topic in review.weak_topics:
        label = " ".join(topic.split()).strip("。.!！,，:：")
        key = unicodedata.normalize("NFKC", label).casefold()
        if key and len(label) <= 32:
            labels.setdefault(key, label)
    return labels


def repeated_topics(history: HistoryStore, goal: str, focus: str) -> tuple[str, ...]:
    since = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    reviews = history.recent_reviews(goal, focus, since=since, limit=REVIEW_LIMIT)
    names: dict[str, str] = {}
    counts: Counter[str] = Counter()
    for review in reviews:
        if not _has_correction(review):
            continue
        for key, label in _skill_labels(review).items():
            names.setdefault(key, label)
            counts[key] += 1
    return tuple(names[key] for key, count in counts.most_common(REVIEW_QUESTION_LIMIT) if count >= 2)


def recent_mistakes(history: HistoryStore, goal: str, focus: str) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    rows = history.recent_titled_reviews(goal, focus, since=since, limit=REVIEW_LIMIT)
    mistakes = []
    for title, review in rows:
        if _has_correction(review):
            mistakes.append({
                "题目": " ".join(title.split())[:QUESTION_TITLE_LENGTH],
                "需要复习的技能": list(_skill_labels(review).values())[:3],
            })
            if len(mistakes) == RECENT_MISTAKE_LIMIT:
                break
    return mistakes


def bind_learning_tools(history: HistoryStore, goal: str, focus: str) -> LearningTools:
    def weak_topics() -> dict:
        with step("get_weak_topics") as event:
            topics = repeated_topics(history, goal, focus)
            event.detail = f"找到 {len(topics)} 个薄弱技能"
            return {"需要复习的技能": topics}

    def mistakes() -> dict:
        with step("get_recent_mistakes") as event:
            items = recent_mistakes(history, goal, focus)
            event.detail = f"找到 {len(items)} 道近期错题"
            return {"近期错题": items}

    return {
        "get_weak_topics": weak_topics,
        "get_recent_mistakes": mistakes,
    }
