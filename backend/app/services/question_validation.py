"""把候选题 JSON 校验为可入队的练习题。"""

from __future__ import annotations

import json
import re
import unicodedata

from backend.app.domain.choices import declares_choice_question, parse_choice_question
from backend.app.domain.models import (
    DIFFICULTIES,
    GENERATED_QUESTION_COUNT,
    QUESTION_PROMPT_LENGTH,
    QUESTION_RUBRIC_LIMIT,
    QUESTION_TAG_LENGTH,
    QUESTION_TITLE_LENGTH,
    PracticeError,
    Question,
)
from backend.app.domain.notes import EvidenceIssues, MAX_QUOTES_PER_SOURCE, SourceMaterial, note_repair_fields
from backend.app.domain.objective_answers import computed_arithmetic_answer, objective_answer_parser
from backend.app.domain.vector_questions import computed_vector_options

_INCOMPLETE_END = re.compile(
    r"(?:^|\n)\s*(?:最终答案|正确答案|答案|解析|示例|理由)\s*[:：]\s*$"
    r"|(?:的(?:原因|作用|粒度|结果|取值)是|(?:主要|分别|包括)如下|(?:因为|例如|比如|以及|从而)\s*[:：,，]?)$"
    r"|请求[^。！？\n]{0,36}可能(?:会)?同时通过$"
    r"|\S\s+(?:because|such as|consists of|as follows)\s*:?$",
    re.IGNORECASE,
)
_INCOMPLETE_ATTRIBUTION = re.compile(
    r"(?:^|\n)[ \t]*(?:\*{0,2}(?:解析|理由|说明)\s*[:：]\*{0,2}\s*)?"
    r"(?:笔记|原文|文档|资料|材料)(?:中)?(?:已|明确|直接)?(?:指出|说明|表明|规定|提到|写道|记载|强调)"
    r"[ \t]*[:：,，。.]?$"
)
_ORDERING = re.compile(r"排序题|流程排序|顺序被打乱|(?:给出|写出|列出|排出|选择)\s*(?:正确的?)?(?:执行|处理|操作|步骤)?顺序")
_BRANCHES = re.compile(
    r"(?:若|如果|当)[^。；\n]{1,100}(?:否则|不然)|"
    r"(?:若|如果|当)[^\n]{1,135}(?:[。；;]|[，,]\s*)(?:若|如果|当)[^\n]{1,65}|"
    r"(?:两个|两种|不同|互斥)(?:条件)?分支|\(\s*[A-H]\s*[|/]\s*[A-H]\s*\)"
)
_SEPARATE = re.compile(r"分(?:情况|支)(?:作答|说明|给出)|分别[^。！？]{0,28}(?:顺序|步骤|说明|给出|作答)|按不同条件(?:分别)?(?:作答|说明|给出)")
_LINEAR_LETTERS = re.compile(r"(?:(?:最终答案|答案)\s*:\s*)?[A-H](?:(?:\s*[,、→>\-]\s*|\s+)[A-H]){1,7}[。.]?")
_STATUS_MENTION = re.compile(
    r"(?:(?:HTTP\s*(?:状态码)?|状态码|返回(?:状态码)?)\s*[:：]?\s*"
    r"([1-5]\d{2}(?:\s+[A-Z][a-z]+)*(?:\s*(?:或|和|、|,|/)\s*[1-5]\d{2})*)"
    r"|([1-5]\d{2})\s+(?:Conflict|Unprocessable (?:Entity|Content)))\b"
)
_STATUS_NUMBER = re.compile(r"\b[1-5]\d{2}\b")


def _question_text(
    value, limit: int | None = None, *, single_line: bool = False, label: str = "文本",
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("字段必须是非空文本")
    value = " ".join(value.split()) if single_line else value.strip()
    if limit is not None and len(value) > limit:
        raise ValueError(f"{label}超过 {limit} 个字符")
    return value


def _display_text(value, limit: int) -> str:
    text = _question_text(value, single_line=True)
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _check_flow(question: Question) -> None:
    task = f"{question.title}\n{question.prompt}"
    if not _ORDERING.search(task):
        return
    normalized = unicodedata.normalize("NFKC", f"{question.prompt}\n{question.reference}")
    first_line = unicodedata.normalize("NFKC", question.reference.splitlines()[0]).strip()
    if _BRANCHES.search(normalized) and (not _SEPARATE.search(question.prompt) or _LINEAR_LETTERS.fullmatch(first_line)):
        raise ValueError("流程包含条件分支，不能要求给出唯一顺序，请按条件分别作答")


def _source_evidence(item: dict, ids: tuple[str, ...], materials: dict[str, SourceMaterial]) -> tuple[tuple[str, str], ...]:
    evidence = item.get("source_evidence")
    if not isinstance(evidence, list):
        raise ValueError("缺少可核对的笔记原文依据")
    quotes: dict[str, list[str]] = {key: [] for key in ids}
    for entry in evidence:
        key = entry.get("source_id") if isinstance(entry, dict) else None
        if not isinstance(key, str) or key not in quotes:
            raise ValueError("笔记原文依据的出处编号无效")
        quote = _question_text(entry.get("quote"), 200, single_line=True, label="原文引用")
        if len(quote) < 4 or quote not in " ".join(materials[key]["text"].split()):
            raise ValueError("引用的文字与笔记原文不符")
        if quote in quotes[key] or len(quotes[key]) >= MAX_QUOTES_PER_SOURCE:
            raise ValueError(f"每个出处最多支持 {MAX_QUOTES_PER_SOURCE} 条不同的短引用")
        quotes[key].append(quote)
    if any(not entries for entries in quotes.values()):
        raise ValueError("每个出处都需要一段笔记原文依据")
    return tuple((materials[key]["citation"], quote) for key in ids for quote in quotes[key])


def _check_sourced_status(question: Question) -> None:
    if not re.search(r"HTTP|状态码|请求|接口", question.prompt, re.IGNORECASE):
        return
    documented = {code for _, quote in question.source_evidence for code in _STATUS_NUMBER.findall(quote)}
    for match in _STATUS_MENTION.finditer(question.reference):
        if set(_STATUS_NUMBER.findall(match[0])) - documented:
            raise ValueError("参考答案包含笔记未给出的状态码，请放入模型补充说明")


def _validate_objective(question: Question, *, incomplete_reference: bool = False) -> None:
    choice = parse_choice_question(question.prompt, title=question.title)
    if choice is None and declares_choice_question(question.prompt, title=question.title):
        raise ValueError("选择题需要两个以上连续编号的有效选项，并明确单选或多选")
    if incomplete_reference:
        return
    parser = objective_answer_parser(question.prompt, title=question.title)
    if parser is None:
        return
    answer = parser(question.reference)
    if answer is None:
        raise ValueError("参考答案无法对应题目，请检查选项或答案格式")
    exact = computed_arithmetic_answer(question.prompt)
    if exact is not None and answer != exact:
        raise ValueError(f"算式的独立计算结果为 {exact}，与参考答案不一致")
    if choice is None:
        return
    correct = computed_vector_options(choice)
    if correct is not None:
        if not correct or (not choice.multiple and len(correct) != 1):
            raise ValueError("向量题的正确选项数量与题型不符")
        expected = frozenset(correct) if choice.multiple else correct[0]
        if answer != expected:
            raise ValueError(f"向量关系的独立计算结果为 {', '.join(correct)}，与参考答案不一致")


def _candidate_items(text: str) -> list[dict]:
    lines = text.strip().splitlines()
    if len(lines) >= 3 and lines[0].lower() in ("```json", "```") and lines[-1] == "```":
        lines = lines[1:-1]
    try:
        data = json.loads("\n".join(lines))
    except json.JSONDecodeError as exc:
        raise PracticeError("模型未返回有效的题目 JSON，请重试。") from exc
    items = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) != GENERATED_QUESTION_COUNT:
        raise PracticeError(f"模型需要返回 {GENERATED_QUESTION_COUNT} 道结构化题目，请重试。")
    return items


def validate_note_repairs(
    text: str, citations: dict[str, SourceMaterial], repairs: dict[int, dict], expected: set[int],
    *, incomplete: set[int] | None = None,
) -> tuple[Question, ...]:
    error = "笔记题修复结果的题号或字段有误，请重试。"
    if set(repairs) != expected:
        raise PracticeError(error)
    items = _candidate_items(text)
    for number, patch in repairs.items():
        item = items[number - 1]
        if not isinstance(patch, dict) or set(patch) != note_repair_fields(item.get("assessment_mode", "open")):
            raise PracticeError(error)
        if incomplete and number in incomplete:
            _check_incomplete_repair(number, item, patch)
        items[number - 1] = {**item, **patch}
    return parse_questions(json.dumps({"questions": items}, ensure_ascii=False), citations)


def _check_incomplete_repair(number: int, item: dict, patch: dict) -> None:
    original = item["reference"].strip().replace("\r\n", "\n")
    fixed = patch["reference"]
    prefix_end = max(original.rfind("\n"), original.rstrip("。！？.!?").rfind("。")) + 1
    prefix, unfinished = original[:prefix_end], original[prefix_end:]
    if not isinstance(fixed, str):
        raise PracticeError(f"第 {number} 题修复改动了原有完整答案，请重新生成。")
    fixed = fixed.strip().replace("\r\n", "\n")
    if not fixed.startswith(prefix):
        raise PracticeError(f"第 {number} 题修复改动了原有完整答案，请重新生成。")
    if patch["reference_extension"] != item.get("reference_extension", "").strip():
        raise PracticeError(f"第 {number} 题修复添加或改动了补充说明，请重新生成。")
    if "rubric" in patch and patch["rubric"] != [rule.strip() for rule in item.get("rubric", [])]:
        raise PracticeError(f"第 {number} 题修复改动了评分标准，请重新生成。")
    if re.match(r"\s*\*{0,2}(?:解析|理由|说明)\s*[:：]", unfinished):
        completion = fixed[len(prefix):].strip()
        if "\n" in completion or re.search(r"[。！？]\s*[^。！？\s”’」』）)]", completion):
            raise PracticeError(f"第 {number} 题修复扩写了残缺解析，请只补齐缺失的解释。")


def parse_questions(text: str, citations: dict[str, SourceMaterial] | None = None) -> tuple[Question, ...]:
    """整批校验，任何一道题无效都不交付部分结果。"""
    return _parse_questions(text, citations)


def inspect_note_candidates(
    text: str, citations: dict[str, SourceMaterial],
) -> tuple[tuple[Question, ...], EvidenceIssues]:
    """标出可定向修复的残缺参考答案，其他格式错误仍拒绝。"""
    incomplete: EvidenceIssues = {}
    return _parse_questions(text, citations, incomplete), incomplete


def _parse_questions(
    text: str, citations: dict[str, SourceMaterial] | None, incomplete: EvidenceIssues | None = None,
) -> tuple[Question, ...]:
    items = _candidate_items(text)

    questions: list[Question] = []
    prompts: set[str] = set()
    for index, item in enumerate(items, start=1):
        try:
            if not isinstance(item, dict):
                raise ValueError("题目必须是 JSON 对象")
            tags = item.get("tags")
            if not isinstance(tags, list) or not 1 <= len(tags) <= 3:
                raise ValueError("需要 1 到 3 个主题标签")
            difficulty = _question_text(item.get("difficulty"), 2)
            if difficulty not in DIFFICULTIES:
                raise ValueError("难度必须为基础、中等或进阶")
            mode = item.get("assessment_mode", "open")
            rubric = item.get("rubric", [])
            if mode not in ("objective", "open"):
                raise ValueError("评测方式必须是 objective 或 open")
            if not isinstance(rubric, list) or len(rubric) > QUESTION_RUBRIC_LIMIT:
                raise ValueError("评分标准应为最多四条的列表")
            if mode == "open" and "assessment_mode" in item and not rubric:
                raise ValueError("开放题需要给出评分标准")
            sources = ()
            evidence = ()
            extension = ""
            if citations:
                source_ids = item.get("source_ids")
                if not isinstance(source_ids, list) or not source_ids or not all(
                    isinstance(key, str) and key in citations for key in source_ids
                ):
                    raise ValueError("缺少有效的笔记出处")
                ids = tuple(dict.fromkeys(source_ids))
                sources = tuple(dict.fromkeys(citations[key]["citation"] for key in ids))
                evidence = _source_evidence(item, ids, citations)
                extra = item.get("reference_extension", "")
                if not isinstance(extra, str) or len(extra.strip()) > 300:
                    raise ValueError("模型补充说明须为 300 字以内的文本")
                extension = extra.strip()
            question = Question(
                title=_display_text(item.get("title"), QUESTION_TITLE_LENGTH),
                prompt=_question_text(item.get("prompt"), QUESTION_PROMPT_LENGTH, single_line=True, label="题干"),
                reference=_question_text(item.get("reference"), 1000),
                tags=tuple(_display_text(tag, QUESTION_TAG_LENGTH) for tag in tags),
                difficulty=difficulty,
                assessment_mode=mode,
                rubric=tuple(_question_text(rule, 100, single_line=True) for rule in rubric),
                sources=sources,
                source_evidence=evidence,
                reference_extension=extension,
            )
            if _INCOMPLETE_END.search(question.prompt):
                raise ValueError("题干结尾不完整")
            unfinished = bool(_INCOMPLETE_END.search(question.reference) or _INCOMPLETE_ATTRIBUTION.search(question.reference))
            if unfinished:
                if incomplete is None:
                    raise ValueError("参考答案结尾不完整")
                incomplete[index] = ("参考答案或解析结尾不完整，请补齐完整的答案和解析",)
            _check_flow(question)
            if citations:
                _check_sourced_status(question)
            if mode == "objective":
                _validate_objective(question, incomplete_reference=unfinished)
            prompt_key = "".join(question.prompt.split()).casefold()
            if prompt_key in prompts:
                raise ValueError("题干重复")
        except ValueError as exc:
            raise PracticeError(f"第 {index} 题格式有误（{exc}），请重试。") from exc
        prompts.add(prompt_key)
        questions.append(question)
    return tuple(questions)
