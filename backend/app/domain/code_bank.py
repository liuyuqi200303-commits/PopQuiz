"""PopQuiz 原创 Python 短题及其固定测试用例。"""

from dataclasses import dataclass

from .models import Question

CODE_STUDY_GOAL = "Python 代码练习"
CODE_TOPICS = {
    "random": "随机基础",
    "strings": "字符串",
    "lists": "列表与遍历",
    "dicts": "字典与集合",
}
CODE_TOPIC_TAGS = {"strings": "字符串", "lists": "遍历", "dicts": "字典"}


@dataclass(frozen=True)
class CodeCase:
    args: tuple
    expected: object


@dataclass(frozen=True)
class CodeExercise:
    question: Question
    signature: str
    examples: tuple[CodeCase, ...]
    hidden: tuple[CodeCase, ...]

    @property
    def starter(self) -> str:
        return f"{self.signature}\n    pass\n"


CODE_EXERCISES = {
    "reminder-gaps": CodeExercise(
        Question(
            "统计相邻提醒的时间差",
            "给定按时间升序排列的提醒时间（单位为分钟），返回每对相邻提醒的时间差。"
            "相同时间的差为 0。时间列表最多 100 项，少于两项时返回空列表。",
            "def reminder_gaps(times: list[int]) -> list[int]:\n"
            "    return [later - earlier for earlier, later in zip(times, times[1:])]",
            ("列表", "遍历"), "基础", code_id="reminder-gaps",
        ),
        "def reminder_gaps(times: list[int]) -> list[int]:",
        (CodeCase(([2, 5, 5, 12],), [3, 0, 7]),),
        (CodeCase(([],), []), CodeCase(([8],), []), CodeCase(([0, 0, 1],), [0, 1])),
    ),
    "study-totals": CodeExercise(
        Question(
            "按主题累计学习时长",
            "给定一组 [主题, 分钟数] 记录，返回主题到总分钟数的字典。"
            "同一主题可能不连续出现，分钟数是非负整数。记录最多 100 条，空输入返回空字典。",
            "def study_totals(records: list[list]) -> dict[str, int]:\n"
            "    totals = {}\n"
            "    for topic, minutes in records:\n"
            "        totals[topic] = totals.get(topic, 0) + minutes\n"
            "    return totals",
            ("字典", "累加"), "基础", code_id="study-totals",
        ),
        "def study_totals(records: list[list]) -> dict[str, int]:",
        (CodeCase(([["物理", 10], ["英语", 8], ["物理", 5]],), {"物理": 15, "英语": 8}),),
        (CodeCase(([],), {}), CodeCase(([["数学", 0]],), {"数学": 0}),
         CodeCase(([["A", 1], ["A", 2], ["A", 3]],), {"A": 6})),
    ),
    "first-review-slot": CodeExercise(
        Question(
            "在空档中安排复习",
            "给定每天可用的分钟数，返回第一个能容纳指定复习时长的日期下标，从 0 开始。"
            "可用分钟数恰好等于复习时长也算可用。没有合适日期时返回 -1，列表最多 100 项。",
            "def first_review_slot(free_minutes: list[int], needed: int) -> int:\n"
            "    for index, minutes in enumerate(free_minutes):\n"
            "        if minutes >= needed:\n"
            "            return index\n"
            "    return -1",
            ("遍历", "边界条件"), "基础", code_id="first-review-slot",
        ),
        "def first_review_slot(free_minutes: list[int], needed: int) -> int:",
        (CodeCase(([5, 20, 15], 15), 1),),
        (CodeCase(([], 10), -1), CodeCase(([9, 10], 10), 1), CodeCase(([1, 4], 5), -1)),
    ),
}

CODE_EXERCISES["normalize-title"] = CodeExercise(
    Question(
        "整理笔记标题",
        "给定一个字符串，去掉首尾空白，把词之间连续的空白合并为一个空格，并将字母转为小写。",
        "def normalize_title(title: str) -> str:\n    return ' '.join(title.lower().split())",
        ("字符串",), "基础", code_id="normalize-title",
    ),
    "def normalize_title(title: str) -> str:",
    (CodeCase(("  Python   Notes  ",), "python notes"),),
    (CodeCase(("",), ""), CodeCase(("  \t ",), ""), CodeCase(("A\tB c",), "a b c")),
)

CODE_QUESTIONS = tuple(exercise.question for exercise in CODE_EXERCISES.values())
