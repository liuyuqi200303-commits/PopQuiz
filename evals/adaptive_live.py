"""配对测试复习安排。默认只读结果，--live 才会产生百炼费用。"""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.app.db.history import HistoryStore
from backend.app.domain.models import PracticeError, Question
from backend.app.integrations.bailian import BailianReviewer
from backend.app.services.practice import PracticeService
from .adaptive import CASES, OUTPUT, hits, ratio, seed_history

MODEL = "qwen4-max"
RESULTS = OUTPUT.with_name("adaptive-live-v1.jsonl")
REPORT = RESULTS.with_suffix(".md")
GROUPS = ("baseline", "adaptive")
SAMPLES = tuple(c for c in CASES if c.name in {
    "单项薄弱", "薄弱回升", "遗漏薄弱项", "多标签重叠", "巩固边界", "熟练边界",
})


def generate(model, case, store, group):
    settings = seed_history(case, store)
    service = PracticeService(model, store)
    # 两组关闭工具选择，保留真实出题图和校验。只在对照组移除画像安排。
    failure = None
    try:
        with patch("backend.app.services.practice.bind_learning_tools", return_value={}):
            if group == "baseline":
                with patch("backend.app.services.practice.plan_targets", return_value=[]):
                    batch = service.generate_for_settings(settings)
            else:
                batch = service.generate_for_settings(settings)
    except PracticeError as exc:
        if service.runs.recent()[0]["detail"] != "失败阶段 · validate":
            raise
        failure = str(exc)
        batch = ()
    run = service.runs.recent()[0]
    return {"case": case.name, "group": group, "model": model.model, "usage": run["usage"],
            "failure": failure, "questions": [asdict(q) for q in batch]}


def read_rows():
    rows = [json.loads(line) for line in RESULTS.read_text(encoding="utf-8").splitlines()] if RESULTS.exists() else []
    expected = {(case.name, group) for case in SAMPLES for group in GROUPS}
    found = {(r["case"], r["group"]) for r in rows}
    if len(found) != len(rows) or not found <= expected or any(
        r["model"] != MODEL or len(r["questions"]) != (0 if r.get("failure") else 5) for r in rows
    ):
        raise ValueError("实验记录重复或不匹配，请先归档旧结果")
    return rows


def collect(rows, model):
    done = {(r["case"], r["group"]) for r in rows}
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=RESULTS.parent) as folder, RESULTS.open("a", encoding="utf-8") as output:
        for i, case in enumerate(SAMPLES):
            for group in (GROUPS if i % 2 == 0 else GROUPS[::-1]):
                if (case.name, group) in done:
                    continue
                store = HistoryStore(Path(folder) / f"{i}-{group}.db")
                row = generate(model, case, store, group)
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
                output.flush()
                rows.append(row)
                print(case.name, group, row["usage"], row["failure"] or "", flush=True)


def delivery_summary(pairs: dict, group: str, label: str) -> str:
    """按全部预期复习位统计可交付结果，校验失败按零命中计。"""
    delivered = valid = tokens = missing = 0
    for case in SAMPLES:
        row = pairs[case.name, group]
        usage = row["usage"]
        tokens += usage["input_tokens"] + usage["output_tokens"]
        missing += usage["missing"]
        if not row.get("failure"):
            valid += 1
            batch = tuple(Question(**q) for q in row["questions"])
            delivered += hits(case.expected, batch, difficulty=True)
    total = sum(len(case.expected) for case in SAMPLES)
    cost = f"已知 {tokens} Token，缺 {missing} 次用量" if missing else f"{tokens} Token"
    return f"- {label}组通过校验 {valid}/{len(SAMPLES)} 批，交付命中 {ratio(delivered, total)}，{cost}"


def report(rows: list[dict]) -> str:
    pairs = {(r["case"], r["group"]): r for r in rows}
    expected = {(case.name, group) for case in SAMPLES for group in GROUPS}
    if set(pairs) != expected or len(pairs) != len(rows):
        raise ValueError("无法汇总缺失或重复的配对记录")
    complete = [case for case in SAMPLES if all(not pairs[case.name, g].get("failure") for g in GROUPS)]
    failures = [r for r in rows if r.get("failure")]
    lines = [
        "# 自适应出题配对实验 v1", "",
        f"模型 {MODEL}。同一 Python 容器方向，6 组模拟历史，每组普通与自适应各出 5 题。"
        "两组关闭工具选择，交替先后顺序，仅自适应组传入复习安排。", "",
        "全部请求按预期标签与难度同时匹配统计交付命中，校验失败按零命中计。", "",
        *[delivery_summary(pairs, group, name)
          for group, name in zip(GROUPS, ("普通", "自适应"), strict=True)],
        *[f"- {r['case']} · {r['group']} · {r['failure']}" for r in failures],
        "", f"以下只统计双方均通过校验的 {len(complete)} 对。失败和未配对批次的用量不计入表内。", "",
        "| 分组 | 薄弱点覆盖 | 复习位标签匹配 | 标签及难度匹配 | 请求 | 输入 Token | 输出 Token | 合计 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    details = ["", "| 场景 | 分组 | 预期复习位 | 薄弱点覆盖 | 标签及难度匹配 | Token |",
               "|---|---|---|---|---|---|"]
    weak_total = sum(len(case.weak) for case in complete)
    slots = sum(len(case.expected) for case in complete)
    for group, label in zip(GROUPS, ("普通", "自适应"), strict=True):
        covered = topical = matched = calls = inputs = outputs = missing = 0
        for case in complete:
            row = pairs[case.name, group]
            batch = tuple(Question(**q) for q in row["questions"])
            if len(batch) != 5 or row["model"] != MODEL:
                raise ValueError("题目数量或模型不一致")
            weak = hits(tuple((topic, "") for topic in case.weak), batch, difficulty=False)
            exact = hits(case.expected, batch, difficulty=True)
            covered += weak
            topical += hits(case.expected, batch, difficulty=False)
            matched += exact
            usage = row["usage"]
            calls += usage["calls"]
            missing += usage["missing"]
            inputs += usage["input_tokens"]
            outputs += usage["output_tokens"]
            tokens = "未知" if usage["missing"] else usage["input_tokens"] + usage["output_tokens"]
            targets = "、".join(f"{topic}·{level}" for topic, level in case.expected)
            details.append(f"| {case.name} | {label} | {targets} | {ratio(weak, len(case.weak))} "
                           f"| {ratio(exact, len(case.expected))} | {tokens} |")
        usage_text = "未知 | 未知 | 未知" if missing else f"{inputs} | {outputs} | {inputs + outputs}"
        lines.append(f"| {label} | {ratio(covered, weak_total)} | {ratio(topical, slots)} "
                     f"| {ratio(matched, slots)} | {calls} | {usage_text} |")
    return "\n".join([*lines, *details, "",
        "按预设标签精确匹配。薄弱点按场景去重，复习位保留重复要求，每题在同一指标内最多命中一次。"
        "无薄弱点时不计入覆盖率。难度由出题模型标注，标签命中不代表题目正确或实际学习提升。"
        "每组只采样一次，未测日常工具调用成本。", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="真实调用百炼并消耗额度")
    args = parser.parse_args()
    rows = read_rows()
    if args.live:
        model = BailianReviewer(model=MODEL, attempts=1, timeout=90)
        if not model.api_key:
            parser.error("缺少百炼密钥")
        try:
            collect(rows, model)
        except PracticeError as exc:
            parser.error(str(exc))
    print(f"已完成 {len(rows)}/{2 * len(SAMPLES)} 批")
    if len(rows) == 2 * len(SAMPLES):
        summary = report(rows)
        REPORT.write_text(summary, encoding="utf-8")
        print(summary)


if __name__ == "__main__":
    main()
