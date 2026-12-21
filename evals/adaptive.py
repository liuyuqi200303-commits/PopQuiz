"""自适应学习离线回放。仅使用合成记录和固定题目，不读取用户数据。"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import permutations
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.db.history import HistoryStore
from backend.app.domain.history import PracticeAttempt
from backend.app.domain.models import Question, ReviewResult
from backend.app.domain.settings import PracticeSettings
from backend.app.services.learning_plan import daily_plan
from backend.app.services.practice import PracticeService

OUTPUT = Path(__file__).resolve().parents[1] / ".data" / "evals" / "adaptive-v1.md"
DAY = date(2026, 12, 20)
Slot = tuple[str, str]


@dataclass(frozen=True)
class Scenario:
    name: str
    history: dict[str, str]  # 从旧到新，1 答对、0 答错
    expected: tuple[Slot, ...]
    weak: tuple[str, ...]
    replay: tuple[Slot, ...]  # 用 / 分隔同一题的多个标签
    submitted: int
    remaining: tuple[Slot, ...]
    minutes: int = 15


LIST = ("列表", "基础")
DICT = ("字典", "基础")
MEDIUM = ("列表", "中等")
HARD = ("列表", "进阶")

# 预期复习位独立标注。回放刻意含漏题、错档、多标签和超额提交。
CASES = (
    Scenario("冷启动", {}, (), (), (), 0, ()),
    Scenario("样本不足", {"列表": "0000"}, (), (), (LIST,), 2, ()),
    Scenario("单项薄弱", {"列表": "10000"}, (LIST, LIST), ("列表",), (LIST, LIST), 1, (LIST,)),
    Scenario("薄弱回升", {"列表": "0000011111"}, (LIST, MEDIUM), ("列表",), (LIST, LIST), 2, ()),
    Scenario("遗漏薄弱项", {"字典": "00000", "列表": "10000"}, (DICT, LIST), ("字典", "列表"),
             (LIST,), 1, (DICT,)),
    Scenario("多标签重叠", {"列表": "00000", "字典": "10000"}, (LIST, DICT), ("列表", "字典"),
             (("列表/字典", "基础"), ("列表/切片", "基础")), 2, ()),
    Scenario("巩固边界", {"列表": "11100"}, (MEDIUM,), (), (MEDIUM,), 5, ()),
    Scenario("熟练边界", {"列表": "11110"}, (HARD,), (), (MEDIUM,), 1, ()),
    Scenario("熟练下滑", {"列表": "1111111100"}, (MEDIUM,), (), (MEDIUM,), 3, (), 6),
    Scenario("长计划", {"列表": "10000"}, (LIST, LIST), ("列表",), (LIST, LIST), 5, (LIST, LIST), 30),
)


class ReplayAuthor:
    """记录工作流实际传入的安排，返回预设批次，避免根据预期现场生成答案。"""

    def __init__(self, replay: tuple[Slot, ...]):
        self.replay = replay
        self.received: tuple[Slot, ...] | None = None

    def generate_candidate_batch(self, goal, *, learning_tools=None, targets=None):
        self.received = tuple((t["topic"], t["difficulty"]) for t in targets or [])
        slots = self.replay + (("字符串", "基础"),) * (5 - len(self.replay))
        questions = [
            {"title": f"练习 {i}", "prompt": f"说明 {tags} 的第 {i} 个使用场景。",
             "reference": f"回放示例 {i}", "tags": tags.split("/"), "difficulty": difficulty,
             "assessment_mode": "open", "rubric": ["说明使用场景"]}
            for i, (tags, difficulty) in enumerate(slots, 1)
        ]
        return json.dumps({"questions": questions}, ensure_ascii=False)


def hits(slots: tuple[Slot, ...], batch: tuple[Question, ...], *, difficulty: bool) -> int:
    """独立评分。最多两个目标、五道题，穷举不同题的分配，避免标签重复记分。"""
    def matches(slot: Slot, question: Question) -> bool:
        topic, level = slot
        return topic in question.tags and (not difficulty or level == question.difficulty)

    return max(sum(matches(slot, q) for slot, q in zip(slots, choice, strict=True))
               for choice in permutations(batch, len(slots)))


@dataclass(frozen=True)
class Result:
    case: Scenario
    strategy_ok: bool
    weak_hits: int
    difficulty_hits: int
    plan_ok: bool
    target: int
    submitted: int


def seed_history(case: Scenario, store: HistoryStore) -> PracticeSettings:
    settings = PracticeSettings(goal="Python", focus="容器", daily_minutes=case.minutes)
    midnight = datetime.combine(DAY, time.min).astimezone()
    for topic, scores in case.history.items():
        question = Question("历史题", "题干", "参考", (topic,))
        for i, score in enumerate(scores):
            store.add(PracticeAttempt(
                f"{topic}-{i}", settings.goal, settings.focus, question, "回放",
                midnight - timedelta(minutes=len(scores) - i), "reviewed",
                ReviewResult(objective_verdict="correct" if score == "1" else "incorrect"),
            ))
    return settings


def measure(case: Scenario, store: HistoryStore) -> Result:
    settings = seed_history(case, store)
    midnight = datetime.combine(DAY, time.min).astimezone()
    author = ReplayAuthor(case.replay)
    batch = PracticeService(author, store).generate_for_settings(settings)
    if len(batch) != 5 or not 0 <= case.submitted <= len(batch):
        raise ValueError(f"{case.name} 的题量或提交数有误")
    # 模拟提交尚未返回点评，避免测量当日进度时改变前一天标注的掌握程度。
    for i, question in enumerate(batch[:case.submitted]):
        store.add(PracticeAttempt(str(i), settings.goal, settings.focus, question, "回放",
                                  midnight + timedelta(minutes=i), "pending"))
    plan = daily_plan(store, settings, DAY)
    remaining = Counter({(item.topic, item.difficulty): item.count for item in plan.remaining_review})
    target = case.minutes // 3
    plan_ok = (plan.submitted == case.submitted and plan.target == target
               and remaining == Counter(case.remaining)
               and plan.remaining_general == max(0, target - case.submitted) - len(case.remaining))
    weak_slots = tuple((topic, "") for topic in case.weak)
    return Result(case, author.received == case.expected, hits(weak_slots, batch, difficulty=False),
                  hits(case.expected, batch, difficulty=True), plan_ok, plan.target, plan.submitted)


def run() -> list[Result]:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT.parent) as folder:
        return [measure(case, HistoryStore(Path(folder) / f"{i}.db")) for i, case in enumerate(CASES)]


def ratio(n: int, d: int) -> str:
    return f"{n}/{d}（{n / d:.1%}）" if d else "—"


def report(rows: list[Result]) -> str:
    if Counter(row.case.name for row in rows) != Counter(case.name for case in CASES):
        raise ValueError("评测场景缺失或重复")
    lines = [
        "# 自适应学习离线回放 v1", "",
        "固定合成历史、题目标签和提交次数，仅验证流程与计算。没有调用真实模型，不能推断学习提升。", "",
        f"- 复习策略符合预期 {ratio(sum(r.strategy_ok for r in rows), len(rows))}",
        f"- 薄弱知识点覆盖 {ratio(sum(r.weak_hits for r in rows), sum(len(r.case.weak) for r in rows))}",
        f"- 主题与难度同时命中 {ratio(sum(r.difficulty_hits for r in rows), sum(len(r.case.expected) for r in rows))}",
        f"- 计划进度与剩余安排符合预期 {ratio(sum(r.plan_ok for r in rows), len(rows))}",
        f"- 模拟题量完成率 {ratio(sum(min(r.target, r.submitted) for r in rows), sum(r.target for r in rows))}",
        "", "覆盖按每场景不同薄弱点计算，难度按预期复习位计算。一道题在每个指标内最多记一次。"
        "无目标时不计入分母。模拟完成率按场景封顶，明细显示原始提交量。", "",
        "| 场景 | 策略 | 薄弱覆盖 | 主题与难度 | 提交/目标 | 计划核对 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(f"| {row.case.name} | {'通过' if row.strategy_ok else '偏差'} "
                     f"| {ratio(row.weak_hits, len(row.case.weak))} "
                     f"| {ratio(row.difficulty_hits, len(row.case.expected))} "
                     f"| {row.submitted}/{row.target} | {'通过' if row.plan_ok else '偏差'} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    results = run()
    summary = report(results)
    OUTPUT.write_text(summary, encoding="utf-8")
    print(summary)
    raise SystemExit(int(any(not r.strategy_ok or not r.plan_ok for r in results)))
