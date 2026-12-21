"""从既有练习历史按需计算画像，删除或补全点评后无需同步第二份记录。"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
import unicodedata

from backend.app.db.history import HistoryStore
from backend.app.domain.history import TopicEvidence

RECENT_LIMIT = 20
WINDOW = 5


@dataclass(frozen=True)
class TopicProfile:
    goal: str
    focus: str
    topic: str
    attempts: int
    correct: int
    accuracy: float
    recent_attempts: int
    recent_accuracy: float
    mastery: Literal["insufficient", "weak", "developing", "proficient"]
    trend: Literal["up", "down", "stable"] | None
    last_practiced_at: datetime


@dataclass(frozen=True)
class KnowledgeProfile:
    graded_attempts: int
    correct: int
    accuracy: float | None
    topics: tuple[TopicProfile, ...]


def _score(item: TopicEvidence) -> bool | None:
    if item.code_verdict:
        return {"通过": True, "答案错误": False, "passed": True, "wrong": False}.get(item.code_verdict)
    return {"correct": True, "incorrect": False}.get(item.objective_verdict)


@dataclass
class _TopicStats:
    name: str
    latest: datetime
    attempts: int = 0
    correct: int = 0
    recent: list[bool] = field(default_factory=list)

    def add(self, score: bool) -> None:
        self.attempts += 1
        self.correct += score
        if len(self.recent) < RECENT_LIMIT:
            self.recent.append(score)

    def profile(self, goal: str, focus: str) -> TopicProfile:
        ratio = sum(self.recent) / len(self.recent)
        if self.attempts < WINDOW:
            mastery = "insufficient"
        elif ratio >= 0.8:
            mastery = "proficient"
        elif ratio >= 0.6:
            mastery = "developing"
        else:
            mastery = "weak"
        trend = None
        if len(self.recent) >= 2 * WINDOW:
            delta = sum(self.recent[:WINDOW]) - sum(self.recent[WINDOW:2 * WINDOW])
            trend = "up" if delta > 0 else "down" if delta < 0 else "stable"
        return TopicProfile(
            goal, focus, self.name, self.attempts, self.correct, self.correct / self.attempts,
            len(self.recent), ratio, mastery, trend, self.latest,
        )


def normalize_topic(tag: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", tag).split())


def knowledge_profile(store: HistoryStore, goal: str = "", focus: str = "") -> KnowledgeProfile:
    groups: dict[tuple[str, str, str], _TopicStats] = {}
    total = correct = 0
    for item in store.topic_evidence(goal, focus):
        score = _score(item)
        if score is None:
            continue
        # 总体按作答计数，多标签题只在各自知识点中分别计一次。
        total += 1
        correct += score
        labels = {}
        for tag in item.tags:
            name = normalize_topic(tag)
            if name:
                labels.setdefault(name.casefold(), name)
        for key, label in labels.items():
            group = (item.goal, item.focus, key)
            if group not in groups:
                groups[group] = _TopicStats(label, item.created_at)
            groups[group].add(score)

    topics = tuple(stats.profile(target, direction) for (target, direction, _), stats in groups.items())
    return KnowledgeProfile(total, correct, correct / total if total else None, topics)
