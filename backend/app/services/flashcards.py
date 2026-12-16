"""生成并校验知识卡。出处由应用根据选中的片段生成。"""

from typing import Protocol

from langsmith import tracing_context

from backend.app.db.flashcards import FlashcardDeck
from backend.app.db.notes import NoteStore
from backend.app.domain.models import PracticeError, Question
from backend.app.domain.notes import MAX_EXCERPTS, NoteExcerpt
from .notes import note_body
from .run_log import step

CARD_COUNT = 3


class FlashcardAuthor(Protocol):
    def draft_flashcards(
        self, topic: str, excerpts: dict[str, NoteExcerpt], *, vocabulary_only: bool = False,
    ) -> dict: ...


def generate_flashcards(
    model: FlashcardAuthor, notes: NoteStore | None, *, topic: str = "", note_id: str = "",
    vocabulary_only: bool = False,
) -> FlashcardDeck:
    selected = {}
    label = topic
    if note_id:
        with step("读取知识卡笔记"):
            excerpts = [excerpt for excerpt in (notes.excerpts(note_id) if notes else ()) if note_body(excerpt)]
            if not excerpts:
                raise PracticeError("找不到这份笔记的可用正文。", retryable=False)
        count = min(len(excerpts), MAX_EXCERPTS)
        # Sample across the note, including the first and last excerpt.
        positions = [i * (len(excerpts) - 1) // max(1, count - 1) for i in range(count)]
        selected = {f"S{i}": excerpts[index] for i, index in enumerate(positions, start=1)}
        label = excerpts[0].name

    with tracing_context(enabled=False), step("生成卡片草稿"):
        response = model.draft_flashcards(topic, selected, vocabulary_only=vocabulary_only)
    items = response.get("cards")
    error = "模型没有返回三张有效且不同的知识卡，请重试。"
    if vocabulary_only:
        hint = "请选择包含词汇和释义的笔记" if note_id else "请输入更具体的词汇主题"
        error = f"模型没有返回三张有效且不同的单词卡。可以重试，或{hint}。"
    if not isinstance(items, list) or len(items) != CARD_COUNT:
        raise PracticeError(error)
    cards = []
    fronts = set()
    for item in items:
        if not isinstance(item, dict):
            raise PracticeError(error)
        values = [item.get(key) for key in ("title", "front", "back")]
        if not all(isinstance(value, str) and 0 < len(value.strip()) <= limit
                   for value, limit in zip(values, (36, 300, 600), strict=True)):
            raise PracticeError(error)
        title, front, back = (value.strip() for value in values)
        card_type = item.get("card_type", "qa")
        if card_type not in ("qa", "vocabulary") or (vocabulary_only and card_type != "vocabulary"):
            raise PracticeError(error)
        if card_type == "vocabulary":
            if len(front) > 36 or len(front.splitlines()) != 1:
                raise PracticeError(error)
            title = front
        front_key = " ".join(front.split()).casefold()
        if front_key in fronts:
            raise PracticeError(error)
        fronts.add(front_key)
        sources = ()
        if selected:
            source = item.get("source_id")
            if not isinstance(source, str) or source not in selected:
                raise PracticeError("模型给出的卡片出处不在所选笔记片段中，请重试。")
            sources = (selected[source].citation,)
        cards.append(Question(title, front, back, difficulty="基础", sources=sources, kind="card",
                              card_type="vocabulary" if card_type == "vocabulary" else None))
    return FlashcardDeck(label, tuple(cards))
