"""把已排队的技能交给相应的桌面窗口。"""

from .flashcard_window import FlashcardWindow
from .practice_window import PracticeWindow


def _topic_options(question, _actions):
    return PracticeWindow, {
        "source": "笔记出题" if question.sources else "AI 出题 · 未引用笔记",
        "verify_reference": question.assessment_mode == "objective",
        "rubric_review": question.assessment_mode == "open",
    }


def _python_options(question, actions):
    code_id = question.code_id
    return PracticeWindow, {
        "source": "Python · AI 题 · 已验证" if code_id and code_id.startswith("ai-") else "Python · 内置题",
        "code_exercise": actions["resolve_code"](code_id) if code_id else None,
        "on_code_submit": actions["submit_code"],
        "on_code_review": actions["review_code"],
    }


def _card_options(_question, actions):
    return FlashcardWindow, {"source": "知识卡", "on_recall": actions["recall"]}


_WINDOWS = {"question": _topic_options, "code": _python_options, "card": _card_options}


def open_skill_window(root, scheduled, *, actions, **common) -> PracticeWindow:
    window, options = _WINDOWS[scheduled.settings.skill.presentation](scheduled.question, actions)
    if scheduled.is_review:
        options["source"] = "知识卡复习"
    return window(root, question=scheduled.question, order=scheduled.order, total=None,
                  automatic=True, **common, **options)
