"""复用路由实验，补齐相同题目的单次直接判分。仅 --live 调用百炼。"""

import argparse
import json

from backend.app.domain.models import PracticeError
from backend.app.services.practice import PracticeService
from .live import DirectGrader, run_one
from .report import VERDICTS, describe, summary_line
from .routing import RESULTS, samples

DIRECT = RESULTS.with_name("grading-direct-v1.jsonl")
REPORT = RESULTS.with_name("grading-v1.md")
MODEL = "qwen4-max"
LABELS = {"direct": "单次直接判分", "baseline": "完整核验与按需裁决", "routed": "智能路由"}


def index_rows(cases, rows, *, partial=False):
    indexed = {}
    expected = {(case.id, group): case.expected for case in cases for group in LABELS}
    for row in rows:
        key = row["id"], row["group"]
        if key in indexed or key not in expected or row["expected"] != expected[key] or row["model"] != MODEL:
            raise ValueError(f"记录重复或题目、模型不匹配 {key}")
        if row["actual"] not in VERDICTS:
            raise ValueError(f"未知判定 {key}")
        indexed[key] = row
    missing = expected.keys() - indexed.keys()
    if any(not partial or group != "direct" for _, group in missing):
        raise ValueError("缺少完整配对记录，请先完成路由实验")
    return indexed


def report(cases, rows):
    indexed = index_rows(cases, rows)
    lines = [
        "# 客观题判分策略对照", "",
        "qwen4-max，同一批固定题与作答，每题每组一次。直接判分为后补实验，另外两组复用路由实验。"
        "不含出题费用。耗时包含初始化和网络波动，跨轮次仅供参考。", "",
        "| 策略 | 符合预期 | 应判覆盖 | 已判准确 | 平均秒数 | 调用 | 已知 Token | 用量缺失次数 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for group, label in LABELS.items():
        lines.append(summary_line(label, [indexed[c.id, group] for c in cases]))
    lines += ["", "符合预期包含应暂缓的歧义题。下表以直接判分为基准，按每题是否符合预期配对。", ""]
    for group in ("baseline", "routed"):
        wins = losses = 0
        for case in cases:
            before = indexed[case.id, "direct"]["actual"] == case.expected
            after = indexed[case.id, group]["actual"] == case.expected
            wins += after and not before
            losses += before and not after
        lines.append(f"- {LABELS[group]}改善 {wins} 题，退步 {losses} 题，持平 {len(cases)-wins-losses} 题。")
    lines += ["", "| 题号 | 类别 | 预期 | 直接 | 完整核验 | 智能路由 |", "|---|---|---|---|---|---|"]
    for case in cases:
        results = " | ".join(describe(indexed[case.id, g]) for g in LABELS)
        lines.append(f"| {case.id} | {case.category} | {case.expected} | {results} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="补齐直接判分记录，消耗百炼额度")
    args = parser.parse_args()
    cases = samples()
    if not RESULTS.exists():
        parser.error("请先运行 evals.routing 完成配对实验")
    rows = [json.loads(line) for path in (RESULTS, DIRECT) if path.exists()
            for line in path.read_text(encoding="utf-8").splitlines()]
    done = index_rows(cases, rows, partial=True)
    pending = [case for case in cases if (case.id, "direct") not in done]
    if pending and not args.live:
        print(f"还缺 {len(pending)} 条直接判分记录。仅 --live 会调用百炼。")
        return
    if pending:
        service = PracticeService(DirectGrader(model=MODEL, attempts=1))
        with DIRECT.open("a", encoding="utf-8") as output:
            for case in pending:
                try:
                    row = run_one("direct", service, case)
                except PracticeError as exc:
                    parser.error(f"{case.id} 中止，{exc}")
                output.write(json.dumps(row) + "\n")
                output.flush()
                rows.append(row)
                print(case.id, row["actual"], flush=True)
    summary = report(cases, rows)
    REPORT.write_text(summary, encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
