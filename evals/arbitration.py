"""固定独立解答，测量冲突裁决的增益。仅 --live 会调用百炼。"""

import argparse
import json

from backend.app.domain.models import PracticeError
from backend.app.domain.objective_answers import objective_answer_parser
from backend.app.integrations.bailian import BailianReviewer
from backend.app.services.practice import PracticeService
from .dataset import DATA, Case, read_records
from .live import DirectGrader, OUTPUT, run_one
from .report import VERDICTS
from .routing import measure

MODEL = "qwen4-max"
RESULTS = OUTPUT.with_name("arbitration-v1.jsonl")
GROUPS = ("direct", "baseline")


def samples():
    cases = read_records(DATA / "arbitration.jsonl", Case)
    for case in cases.values():
        parse = objective_answer_parser(case.question)
        if not parse or any(parse(text) is None for text in (case.answer, case.reference)):
            raise ValueError(f"{case.id} 题目或答案无法解析")
        if case.ground_truth:
            correct = parse(case.ground_truth)
            if correct is None or (correct == parse(case.answer)) != (case.expected == "correct"):
                raise ValueError(f"{case.id} 标注不一致")
    return cases


class ObservedPractice(PracticeService):
    """只在评测进程记录同一次核验结果，不修改真实工作流。"""

    def _verify_reference(self, prompt, reference):
        self.check = super()._verify_reference(prompt, reference)
        return self.check


def full_trial(model, case):
    service = ObservedPractice(model)
    row = measure("baseline", service, case)
    check = service.check
    parse = objective_answer_parser(case.question)
    selected = check.get("verified_reference")
    independent = check["independent_answer"]
    row["solver"] = independent.splitlines()[0] if independent else ""
    row["selected"] = selected.splitlines()[0] if selected else None
    row["judge_usage"] = next((step["usage"] for step in service.runs.recent()[0]["steps"]
                               if step["role"] == "judge"), None)
    # 只有冲突分支改变策略。歧义、不可比较和一致分支完整保留原判定。
    row["paused"] = row["solver_only"] = row["actual"]
    if row["comparison"] == "conflict":
        row["paused"] = "abstain"
        row["solver_only"] = "correct" if parse(independent) == parse(case.answer) else "incorrect"
    return row


def load(cases):
    rows = {}
    if RESULTS.exists():
        for line in RESULTS.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            key = row["id"], row["group"]
            if (key in rows or key[0] not in cases or key[1] not in GROUPS
                    or row["model"] != MODEL or row["expected"] != cases[key[0]].expected):
                raise ValueError(f"记录重复或不匹配 {key}")
            rows[key] = row
    return rows


def collect(cases, rows):
    direct = PracticeService(DirectGrader(model=MODEL, attempts=1))
    model = BailianReviewer(model=MODEL, attempts=1)
    if not model.api_key:
        raise PracticeError("缺少 DASHSCOPE_API_KEY")
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS.open("a", encoding="utf-8") as output:
        for i, case in enumerate(cases.values()):
            for group in (GROUPS if i % 2 == 0 else GROUPS[::-1]):
                key = case.id, group
                if key in rows:
                    continue
                row = run_one(group, direct, case) if group == "direct" else full_trial(model, case)
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
                output.flush()
                rows[key] = row
                print(*key, row["actual"], row["comparison"], flush=True)


def tokens(rows):
    if any(row["missing"] for row in rows):
        return "未知"
    return str(sum(row["input_tokens"] + row["output_tokens"] for row in rows))


def report(cases, rows):
    if set(rows) != {(key, group) for key in cases for group in GROUPS}:
        raise ValueError("需要所有题目的配对结果")
    direct = [rows[key, "direct"] for key in cases]
    full = [rows[key, "baseline"] for key in cases]
    conflicts = [r for r in full if r["comparison"] == "conflict"]
    usage = [r["judge_usage"] for r in conflicts]
    lines = [
        "# 冲突裁决专项实验", "",
        f"{MODEL}，每题直接判分与完整核验各执行一次。两种冲突替代策略复用同一独立解答，"
        "仅在冲突时改变处理方式。符合预期含正确暂缓，覆盖与已判准确只统计有标准答案的题。", "",
        "| 策略 | 符合预期 | 应判覆盖 | 已判准确 | 歧义暂缓 |",
        "|---|---|---|---|---|",
    ]
    for label, batch, field in (
        ("直接判分", direct, "actual"), ("冲突暂缓（回放）", full, "paused"),
        ("冲突采信独立答案（回放）", full, "solver_only"), ("按需裁决", full, "actual"),
    ):
        valid = [r for r in batch if r["expected"] != "abstain"]
        graded = [r for r in valid if r[field] in ("correct", "incorrect")]
        matches = sum(r[field] == r["expected"] for r in batch)
        accurate = sum(r[field] == r["expected"] for r in graded)
        blocked = sum(r[field] == r["expected"] == "abstain" for r in batch)
        lines.append(f"| {label} | {matches}/{len(batch)} | {len(graded)}/{len(valid)} "
                     f"| {accurate}/{len(graded)} | {blocked}/{len(batch)-len(valid)} |")

    # 判错也可能是因为参考和用户作答都错，单独核对裁决采用的答案。
    resolved = [r for r in conflicts if r["selected"]]
    correct_keys = 0
    for row in resolved:
        case = cases[row["id"]]
        parse = objective_answer_parser(case.question)
        if case.ground_truth and parse(row["selected"]) == parse(case.ground_truth):
            correct_keys += 1
    wins = sum(r["actual"] == r["expected"] != r["solver_only"] for r in conflicts)
    losses = sum(r["solver_only"] == r["expected"] != r["actual"] for r in conflicts)
    wrong = [r for r in full if cases[r["id"]].category == "wrong_reference"]
    missed = [r["id"] for r in wrong if r["comparison"] == "agree"]
    lines += [
        "", f"- {len(wrong)} 道错误参考题中，{len(missed)} 道与错误参考一致而漏检（{'、'.join(missed) or '无'}）。",
        "", f"- {len(conflicts)} 次冲突，裁决选定 {len(resolved)} 次，其中 {correct_keys} 次选中标准答案。",
        f"- 相比冲突时直接采信独立答案，裁决改善 {wins} 题，退步 {losses} 题。",
        f"- 直接判分 {tokens(direct)} Token，完整核验 {tokens(full)} Token，其中裁决占 {tokens(usage)} Token。",
        "", "| 题号 | 标准答案 | 参考 | 独立解答 | 触发裁决 | 最终采纳 | 直接 | 完整核验 | 预期 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in full:
        case = cases[row["id"]]
        parse = objective_answer_parser(case.question)
        def label(answer):
            if not answer:
                return "—"
            value = parse(answer)
            return "".join(sorted(value)) if value else "未解析"
        lines.append(f"| {case.id} | {case.ground_truth or '歧义'} | {case.reference} | {label(row['solver'])} "
                     f"| {'是' if row['judged'] else '否'} | {label(row['selected'])} "
                     f"| {VERDICTS[rows[case.id, 'direct']['actual']]} | {VERDICTS[row['actual']]} "
                     f"| {VERDICTS[case.expected]} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="补齐缺少的判分记录，消耗百炼额度")
    args = parser.parse_args()
    cases = samples()
    rows = load(cases)
    if args.live:
        try:
            collect(cases, rows)
        except PracticeError as exc:
            parser.error(str(exc))
    print(f"已完成 {len(rows)}/{2 * len(cases)} 条判分记录")
    if len(rows) == 2 * len(cases):
        summary = report(cases, rows)
        RESULTS.with_suffix(".md").write_text(summary, encoding="utf-8")
        print(summary)


if __name__ == "__main__":
    main()
