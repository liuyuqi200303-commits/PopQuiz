"""更换独立求解模型，保持裁决模型和强制核验路径一致。"""

import argparse
from dataclasses import dataclass
import json

from backend.app.domain.models import PracticeError
from backend.app.domain.objective_answers import objective_answer_parser
from backend.app.integrations.bailian import BailianReviewer
from .arbitration import MODEL, RESULTS, full_trial, load, samples, tokens

SOLVER = "deepseek-v4-flash-0731"
OUTPUT = RESULTS.with_name("cross-model-v1.jsonl")


@dataclass
class SplitRoles:
    solver: BailianReviewer
    judge: BailianReviewer

    @property
    def model(self):
        return self.solver.model

    def solve_for_audit(self, prompt):
        return self.solver.solve_for_audit(prompt)

    def judge_question(self, prompt, reference, independent_answer):
        return self.judge.judge_question(prompt, reference, independent_answer)


def read_trials(cases):
    existing = load(cases)
    baseline = {key: row for (key, group), row in existing.items() if group == "baseline"}
    if baseline.keys() != cases.keys():
        raise ValueError("需要先完成 evals.arbitration 的完整核验组")
    mixed = {}
    if OUTPUT.exists():
        for line in OUTPUT.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            key = row["id"]
            if (key not in cases or key in mixed or row["model"] != SOLVER or row["judge_model"] != MODEL
                    or row["expected"] != cases[key].expected or row["routes"] != ["verify"]):
                raise ValueError(f"异构实验记录重复或不匹配 {key}")
            mixed[key] = row
    return baseline, mixed


def collect(cases, mixed):
    roles = SplitRoles(BailianReviewer(model=SOLVER, attempts=1), BailianReviewer(model=MODEL, attempts=1))
    if not roles.solver.api_key:
        raise PracticeError("缺少 DASHSCOPE_API_KEY")
    with OUTPUT.open("a", encoding="utf-8") as output:
        for key, case in cases.items():
            if key in mixed:
                continue
            row = full_trial(roles, case)
            row.update(group="cross_model", judge_model=roles.judge.model)
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            mixed[key] = row
            print(key, row["comparison"], row["actual"], flush=True)


def correct_answer(case, row, field):
    if not case.ground_truth or not row[field]:
        return False
    parse = objective_answer_parser(case.question)
    return parse(row[field]) == parse(case.ground_truth)


def report(cases, baseline, mixed):
    if not cases or baseline.keys() != cases.keys() or mixed.keys() != cases.keys():
        raise ValueError("缺少配对结果")
    valid = [key for key, c in cases.items() if c.ground_truth]
    wrong = [key for key, c in cases.items() if c.category == "wrong_reference"]
    lines = [
        "# 异构求解与同模型核验对照", "",
        f"同模型组复用 {MODEL} 专项实验，异构组用 {SOLVER} 求解。两组均由 {MODEL} 按需裁决。"
        "直接使用固定题目和人工标注的参考答案，每题每组一次，强制完整核验。", "",
        "| 组别 | 符合预期 | 已判正确/已判 | 正确采纳/明确题 | 错误参考一致漏检 | 裁决次数 | 调用 | Token |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, rows in (("同模型", baseline), ("异构", mixed)):
        graded = [k for k in valid if rows[k]["actual"] in ("correct", "incorrect")]
        matches = sum(rows[k]["actual"] == c.expected for k, c in cases.items())
        accurate = sum(rows[k]["actual"] == cases[k].expected for k in graded)
        selected = sum(correct_answer(cases[k], rows[k], "selected") for k in valid)
        missed = sum(rows[k]["comparison"] == "agree" for k in wrong)
        judges = sum(r["judged"] for r in rows.values())
        calls = sum(r["calls"] for r in rows.values())
        lines.append(f"| {name} | {matches}/{len(cases)} | {accurate}/{len(graded)} | {selected}/{len(valid)} "
                     f"| {missed}/{len(wrong)} | {judges} | {calls} | {tokens(rows.values())} |")
    lines += ["", "符合预期包含歧义题正确暂缓。正确采纳要求最终选定的答案匹配标准答案，明确题暂缓不记命中。"
              "一致漏检只统计独立答案与错误参考一致的情况。Token 数不等于金额。", "",
              "| 题号 | 标准 | 参考 | 同模型求解 → 采纳 | 异构求解 → 采纳 | 同模型判定 | 异构判定 | 预期 |",
              "|---|---|---|---|---|---|---|---|"]
    for key, case in cases.items():
        parse = objective_answer_parser(case.question)

        def path(row):
            def label(text):
                value = parse(text) if text else None
                return "".join(sorted(value)) if value else "—"
            return f"{label(row['solver'])} → {label(row['selected'])}"

        a, b = baseline[key], mixed[key]
        lines.append(f"| {key} | {case.ground_truth or '歧义'} | {case.reference} | {path(a)} | {path(b)} "
                     f"| {a['actual']} | {b['actual']} | {case.expected} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="补齐异构组记录，消耗百炼额度")
    args = parser.parse_args()
    cases = samples()
    baseline, mixed = read_trials(cases)
    if args.live:
        try:
            collect(cases, mixed)
        except PracticeError as exc:
            parser.error(str(exc))
    print(f"已完成 {len(mixed)}/{len(cases)} 道异构核验")
    if len(mixed) == len(cases):
        summary = report(cases, baseline, mixed)
        OUTPUT.with_suffix(".md").write_text(summary, encoding="utf-8")
        print(summary)


if __name__ == "__main__":
    main()
