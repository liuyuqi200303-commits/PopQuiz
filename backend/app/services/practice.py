"""出题与点评的应用入口。"""

import json
from collections import OrderedDict
from dataclasses import replace
from functools import cached_property, partial
from random import choice, sample
from typing import Protocol
from threading import Lock

from langsmith import tracing_context

from backend.app.db.history import HistoryStore
from backend.app.db.flashcards import FlashcardStore
from backend.app.db.notes import NoteStore
from backend.app.domain.audit import AuditDecision, AuditResult
from backend.app.domain.code_bank import CODE_EXERCISES, CODE_QUESTIONS, CODE_TOPIC_TAGS, CODE_TOPICS, CodeExercise
from backend.app.domain.history import LearningTools
from backend.app.domain.models import PracticeError, Question, ReviewResult
from backend.app.domain.notes import Embedder, EvidenceIssues, NoteExcerpt, SourceMaterial
from backend.app.domain.objective_answers import objective_answer_parser
from backend.app.domain.settings import MAX_FOCUS_LENGTH, PracticeSettings

from backend.app.workflows.generation import GenerationInput, build_generation_workflow
from backend.app.workflows.question_audit import build_question_audit
from backend.app.workflows.reference_check import build_reference_check

from .learning_memory import bind_learning_tools
from .code_generation import CodeAuthor, generate_checked_code
from .flashcards import FlashcardAuthor, generate_flashcards
from .hybrid_notes import search_hybrid_notes
from .notes import search_notes
from .practice_skills import register_skills


class ModelGateway(CodeAuthor, FlashcardAuthor, Protocol):
    def describe(self) -> str: ...

    def review_code(self, context: dict) -> ReviewResult: ...

    def generate_candidate_batch(
        self, goal: str, *, learning_tools: LearningTools | None = None,
        note_sources: dict[str, NoteExcerpt] | None = None,
    ) -> str: ...

    def suggest_direction_candidates(self, goal: str) -> str: ...

    def verify_sourced_answers(self, questions: dict[int, dict]) -> EvidenceIssues: ...

    def repair_sourced_answers(
        self, questions: dict[int, dict], issues: EvidenceIssues, citations: dict[str, SourceMaterial],
    ) -> dict[int, dict]: ...

    def review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult: ...

    def review_by_rubric(self, prompt: str, rubric: tuple[str, ...], answer: str) -> ReviewResult: ...

    def solve_for_audit(self, prompt: str) -> str: ...

    def judge_question(self, prompt: str, reference: str, independent_answer: str) -> AuditDecision: ...


class PracticeService:
    def __init__(
        self, model: ModelGateway, history: HistoryStore | None = None, notes: NoteStore | None = None,
        embedder: Embedder | None = None,
        cards: FlashcardStore | None = None,
    ) -> None:
        self.model = model
        self.history = history
        self.notes = notes
        self.embedder = embedder
        self.cards = cards
        self._code_exercises: OrderedDict[str, CodeExercise] = OrderedDict()
        self._code_lock = Lock()
        self._skills = register_skills(self._prepare_topic, self._prepare_ai_python, self._load_cards)

    def _load_cards(self) -> tuple[Question, ...]:
        deck = self.cards.load() if self.cards else None
        return deck.cards if deck else ()

    def set_model(self, model: ModelGateway) -> None:
        self.model = model
        for workflow in ("_generation_workflow", "_reference_workflow", "_audit_workflow"):
            self.__dict__.pop(workflow, None)

    def create_flashcards(self, *, topic: str = "", note_id: str = "", vocabulary_only: bool = False):
        return generate_flashcards(self.model, self.notes, topic=topic, note_id=note_id, vocabulary_only=vocabulary_only)

    def code_exercise(self, code_id: str) -> CodeExercise | None:
        with self._code_lock:
            return CODE_EXERCISES.get(code_id) or self._code_exercises.get(code_id)

    @cached_property
    def _generation_workflow(self):
        bind_tools = partial(bind_learning_tools, self.history) if self.history is not None else None
        retrieve = self._retrieve_notes if self.notes is not None else None
        verify_evidence = self.model.verify_sourced_answers if retrieve is not None else None
        repair_evidence = self.model.repair_sourced_answers if retrieve is not None else None
        return build_generation_workflow(self.model.generate_candidate_batch, bind_tools, retrieve, verify_evidence, repair_evidence)

    def _retrieve_notes(self, goal: str, focus: str, hybrid: bool) -> tuple[NoteExcerpt, ...]:
        if self.notes is None:
            return ()
        if hybrid and self.embedder is not None:
            return search_hybrid_notes(self.notes, self.embedder, goal, focus)
        return search_notes(self.notes, goal, focus)

    def generate_questions(self, goal: str) -> tuple[Question, ...]:
        return self._generate({"goal": goal})

    def generate_for_settings(self, settings: PracticeSettings) -> tuple[Question, ...]:
        return self._skills[settings.skill.id].prepare(settings)

    def _prepare_ai_python(self, settings: PracticeSettings) -> tuple[Question, ...]:
        topic = settings.code_topic
        if topic in CODE_TOPIC_TAGS:
            tag = CODE_TOPIC_TAGS[topic]
            fallback = tuple(question for question in CODE_QUESTIONS if tag in question.tags)
        else:
            topic = choice(tuple(CODE_TOPIC_TAGS))
            fallback = tuple(sample(CODE_QUESTIONS, k=len(CODE_QUESTIONS)))
        goal = f"只练习 Python 基础技能「{CODE_TOPICS[topic]}」。出一道可独立完成的短函数题。"
        try:
            with tracing_context(enabled=False):
                exercise = generate_checked_code(self.model, goal)
        except PracticeError:
            return fallback
        with self._code_lock:
            self._code_exercises[exercise.question.code_id] = exercise
            if len(self._code_exercises) > 64:
                self._code_exercises.popitem(last=False)
        return (exercise.question, *fallback)

    def _prepare_topic(self, settings: PracticeSettings) -> tuple[Question, ...]:
        return self._generate({
            "goal": settings.generation_goal,
            "history_goal": settings.goal,
            "history_focus": settings.focus,
            "hybrid_retrieval": settings.hybrid_retrieval,
        })

    def _generate(self, request: GenerationInput) -> tuple[Question, ...]:
        with tracing_context(enabled=False):
            state = self._generation_workflow.invoke(request)
        if "error" in state:
            error = state["error"]
            raise PracticeError(error["message"], retryable=error["retryable"])
        return tuple(Question(**record) for record in state["questions"])

    def review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult:
        return self.model.review(question_prompt, reference, answer)

    def review_code(self, context: dict) -> ReviewResult:
        with tracing_context(enabled=False):
            return self.model.review_code(context)

    def review_open_answer(
        self, prompt: str, example: str, answer: str, rubric: tuple[str, ...],
    ) -> ReviewResult:
        criteria = rubric or ("是否完成题目要求", "内容是否清楚且有依据", "表达是否清晰")
        return replace(self.model.review_by_rubric(prompt, criteria, answer), example_answer=example)

    @cached_property
    def _reference_workflow(self):
        return build_reference_check(self.model.solve_for_audit, self.model.judge_question)

    def review_with_verified_reference(
        self, prompt: str, reference: str, answer: str, *, tags: tuple[str, ...] = (),
    ) -> ReviewResult:
        with tracing_context(enabled=False):
            state = self._reference_workflow.invoke({"prompt": prompt, "reference": reference})
        verified = state.get("verified_reference")
        if not verified:
            return ReviewResult(confirmation_reason=state["confirmation_reason"])
        parser = objective_answer_parser(prompt)
        if parser is not None:
            expected, actual = parser(verified), parser(answer)
            if expected is None:
                return ReviewResult(confirmation_reason="核验后的答案无法转换为可判分格式，本题暂不判断正误。")
            if actual is None:
                return ReviewResult(verified_reference=verified, objective_verdict="unrecognized")
            if actual == expected:
                return ReviewResult(verified_reference=verified, objective_verdict="correct",
                                    feedback_separated=True, correct_points=("你的答案与核实后的参考答案一致。",))
            return ReviewResult(verified_reference=verified, objective_verdict="incorrect", feedback_separated=True,
                                supplement_points=("你的答案与核实后的参考答案不一致。",), weak_topics=tags)
        return replace(self.review(prompt, verified, answer), verified_reference=verified)

    @cached_property
    def _audit_workflow(self):
        return build_question_audit(
            self.generate_questions, self.model.solve_for_audit, self.model.judge_question,
        )

    def audit_question(self, goal: str) -> AuditResult:
        with tracing_context(enabled=False):
            state = self._audit_workflow.invoke({"goal": goal})
        return AuditResult(state["question"], state["independent_answer"], state["decision"])

    def suggest_directions(self, goal: str) -> tuple[str, ...]:
        raw = self.model.suggest_direction_candidates(goal)
        try:
            payload = json.loads(raw)
            directions = payload.get("directions") if isinstance(payload, dict) else None
            if isinstance(directions, list) and len(directions) == 3:
                if all(isinstance(item, str) for item in directions):
                    cleaned = tuple(" ".join(item.split()) for item in directions)
                    if (
                        all(0 < len(item) <= MAX_FOCUS_LENGTH for item in cleaned)
                        and len({item.casefold() for item in cleaned}) == 3
                    ):
                        return cleaned
        except json.JSONDecodeError:
            pass
        raise PracticeError("模型没有给出三个有效的学习方向，请重试或使用自定义。")
