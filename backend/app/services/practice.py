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
from backend.app.domain.audit import AuditDecision, AuditResult, IndependentSolution
from backend.app.domain.code_bank import CODE_EXERCISES, CODE_QUESTIONS, CODE_TOPIC_TAGS, CODE_TOPICS, CodeExercise
from backend.app.domain.history import LearningTools, PracticeTarget
from backend.app.domain.fill_blanks import FillAnswer
from backend.app.domain.models import PracticeError, Question, ReviewResult
from backend.app.domain.notes import Embedder, EvidenceIssues, NoteExcerpt, SourceMaterial
from backend.app.domain.objective_answers import objective_answer_parser
from backend.app.domain.settings import MAX_FOCUS_LENGTH, PracticeSettings

from backend.app.workflows.generation import GenerationInput, build_generation_workflow
from backend.app.workflows.question_audit import build_question_audit
from backend.app.workflows.reference_check import build_reference_check
from backend.app.workflows.review import build_review_workflow

from .adaptive_practice import matched_targets, plan_targets
from .learning_memory import bind_learning_tools
from .code_generation import CodeAuthor, generate_checked_code
from .flashcards import FlashcardAuthor, generate_flashcards
from .hybrid_notes import search_hybrid_notes
from .notes import search_notes
from .practice_skills import register_skills
from .run_log import RunLog, step


class ModelGateway(CodeAuthor, FlashcardAuthor, Protocol):
    def describe(self) -> str: ...

    def review_code(self, context: dict) -> ReviewResult: ...

    def generate_candidate_batch(
        self, goal: str, *, learning_tools: LearningTools | None = None,
        targets: list[PracticeTarget] | None = None,
        note_sources: dict[str, NoteExcerpt] | None = None,
    ) -> str: ...

    def suggest_direction_candidates(self, goal: str) -> str: ...

    def verify_sourced_answers(self, questions: dict[int, dict]) -> EvidenceIssues: ...

    def repair_sourced_answers(
        self, questions: dict[int, dict], issues: EvidenceIssues, citations: dict[str, SourceMaterial],
    ) -> dict[int, dict]: ...

    def review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult: ...

    def review_by_rubric(self, prompt: str, rubric: tuple[str, ...], answer: str) -> ReviewResult: ...

    def quick_choice(self, prompt: str) -> str | None: ...

    def solve_for_audit(self, prompt: str) -> IndependentSolution: ...

    def judge_question(self, prompt: str, reference: str, independent_answer: str) -> AuditDecision: ...


class PracticeService:
    def __init__(
        self, model: ModelGateway, history: HistoryStore | None = None, notes: NoteStore | None = None,
        embedder: Embedder | None = None,
        cards: FlashcardStore | None = None,
    ) -> None:
        self.model = model
        self.runs = RunLog()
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
        for workflow in ("_generation_workflow", "_reference_workflow", "_review_workflow", "_audit_workflow"):
            self.__dict__.pop(workflow, None)

    def create_flashcards(self, *, topic: str = "", note_id: str = "", vocabulary_only: bool = False):
        with self.runs.task("生成知识卡"):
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
        planner = partial(plan_targets, self.history) if self.history is not None else None
        return build_generation_workflow(
            self.model.generate_candidate_batch, bind_tools, retrieve, verify_evidence, repair_evidence,
            planner=planner,
        )

    def _retrieve_notes(self, goal: str, focus: str, hybrid: bool) -> tuple[NoteExcerpt, ...]:
        if self.notes is None:
            return ()
        with step("检索笔记") as event:
            if hybrid and self.embedder is not None:
                excerpts = search_hybrid_notes(self.notes, self.embedder, goal, focus)
            else:
                excerpts = search_notes(self.notes, goal, focus)
            event.detail = f"命中 {len(excerpts)} 个片段"
            return excerpts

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
        with self.runs.task("准备 Python 代码题", role="generation") as task, tracing_context(enabled=False):
            try:
                with step("生成并验证代码题"):
                    exercise = generate_checked_code(self.model, goal)
            except PracticeError:
                task.detail = "已回退到内置题"
                task.outcome = "fallback"
                return fallback
            task.detail = "已验证生成题"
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
        with self.runs.task("主题出题", role="generation") as task, tracing_context(enabled=False):
            state = self._generation_workflow.invoke(request)
            if "error" in state:
                error = state["error"]
                task.detail = f"失败阶段 · {error['stage']}"
                raise PracticeError(error["message"], retryable=error["retryable"])
            questions = tuple(Question(**record) for record in state["questions"])
            task.detail = f"已生成 {len(questions)} 题"
            if targets := state.get("targets"):
                task.detail += f" · 自适应标签与难度命中 {matched_targets(targets, questions)}/{len(targets)}"
            return questions

    @cached_property
    def _review_workflow(self):
        return build_review_workflow(
            grade=self._grade_verified, verify=self._verify_reference, quick=self._quick_choice,
            rubric=self._review_open_answer, direct=self._direct_review,
        )

    def review(
        self, question_prompt: str, reference: str, answer: str, *,
        assessment_mode: str = "objective", verify_reference: bool = False,
        rubric: tuple[str, ...] = (), tags: tuple[str, ...] = (),
    ) -> ReviewResult:
        name = "开放题点评" if assessment_mode == "open" else "答案点评"
        verify = verify_reference and assessment_mode == "objective"
        if verify:
            name = "客观题核验与点评"
        # 核验异常也应进入统计分母。成功分流到本地时再排除。
        with self.runs.task(name, role="verification" if verify else None) as task, tracing_context(enabled=False):
            state = self._review_workflow.invoke({
                "prompt": question_prompt, "reference": reference, "answer": answer,
                "assessment_mode": assessment_mode, "verify_reference": verify_reference,
                "rubric": rubric, "tags": tags,
            })
            decision = state["decision"]
            task.detail = decision.reason
            if decision.route not in ("verify", "quick"):
                task.role = None
            elif state["result"].confirmation_reason:
                task.detail = "参考答案未核实"
            return state["result"]

    def _quick_choice(self, prompt: str) -> str | None:
        return self.model.quick_choice(prompt)

    def _direct_review(self, question_prompt: str, reference: str, answer: str) -> ReviewResult:
        with step("模型点评", role="reviewer"):
            return self.model.review(question_prompt, reference, answer)

    def review_code(self, context: dict) -> ReviewResult:
        with self.runs.task("代码点评"), tracing_context(enabled=False), step("根据判题结果点评", role="reviewer"):
            return self.model.review_code(context)

    def _review_open_answer(
        self, prompt: str, example: str, answer: str, rubric: tuple[str, ...],
    ) -> ReviewResult:
        criteria = rubric or ("是否完成题目要求", "内容是否清楚且有依据", "表达是否清晰")
        with step("按评分标准点评", role="reviewer"):
            return replace(self.model.review_by_rubric(prompt, criteria, answer), example_answer=example)

    @cached_property
    def _reference_workflow(self):
        return build_reference_check(self.model.solve_for_audit, self.model.judge_question)

    def _verify_reference(self, prompt: str, reference: str) -> dict:
        return self._reference_workflow.invoke({"prompt": prompt, "reference": reference})

    def review_with_verified_reference(
        self, prompt: str, reference: str, answer: str, *, tags: tuple[str, ...] = (),
    ) -> ReviewResult:
        return self.review(prompt, reference, answer, verify_reference=True, tags=tags)

    def _grade_verified(
        self, prompt: str, verified: str, answer: str, tags: tuple[str, ...],
    ) -> ReviewResult:
        parser = objective_answer_parser(prompt)
        if parser is not None:
            with step("程序判分"):
                expected, actual = parser(verified), parser(answer)
            if expected is None:
                return ReviewResult(confirmation_reason="核验后的答案无法转换为可判分格式，本题暂不判断正误。")
            if actual is None:
                return ReviewResult(verified_reference=verified, objective_verdict="unrecognized")
            if actual == expected:
                return ReviewResult(verified_reference=verified, objective_verdict="correct",
                                    feedback_separated=True, correct_points=("你的答案与核实后的参考答案一致。",))
            if isinstance(expected, FillAnswer) and not expected.exact:
                return self._review_text(prompt, verified, answer)
            return ReviewResult(verified_reference=verified, objective_verdict="incorrect", feedback_separated=True,
                                supplement_points=("你的答案与核实后的参考答案不一致。",), weak_topics=tags)
        return self._review_text(prompt, verified, answer)

    def _review_text(self, prompt: str, verified: str, answer: str) -> ReviewResult:
        with step("模型点评", role="reviewer"):
            return replace(self.model.review(prompt, verified, answer), verified_reference=verified)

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
        with self.runs.task("推荐学习方向"):
            with step("生成推荐方向"):
                raw = self.model.suggest_direction_candidates(goal)
            with step("校验推荐方向"):
                return self._parse_directions(raw)

    @staticmethod
    def _parse_directions(raw: str) -> tuple[str, ...]:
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
