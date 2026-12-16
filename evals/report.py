"""读取两次本地试验结果，生成逐题配对的 Markdown 报告。不会调用模型。"""

import json
from pathlib import Path

from .dataset import DATA, Case, read_records
from .live import GROUPS, OUTPUT, PILOT

BASELINE = OUTPUT.with_name("pilot.jsonl")
REPORT = OUTPUT.with_name("comparison.md")
LABELS = {"direct": "直接判分", "verify": "独立核验", "arbitrate": "按需裁决"}
VERDICTS = {
    "correct": "判对", "incorrect": "判错", "abstain": "暂缓",
    "unrecognized": "无法识别", "no_verdict": "无判定",
}


def load_trial(path: Path, cases: dict[str, Case]) -> dict[tuple[str, str], dict]:
    rows = {}
    expected = {(group, sample) for group in GROUPS for sample in PILOT}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = row["group"], row["id"]
        if key not in expected or key in rows:
            raise ValueError(f"{path.name} 含重复或未知记录 {key}")
        if row["expected"] != cases[row["id"]].expected or row["actual"] not in VERDICTS:
            raise ValueError(f"{path.name} 的判定标签有误 {key}")
        rows[key] = row
    if rows.keys() != expected:
        raise ValueError(f"{path.name} 缺少 {len(expected - rows.keys())} 条结果")
    return rows


def summary_line(label: str, rows: list[dict]) -> str:
    required = [r for r in rows if r["expected"] != "abstain"]
    graded = [r for r in required if r["actual"] in ("correct", "incorrect")]
    matches = sum(r["expected"] == r["actual"] for r in rows)
    correct = sum(r["expected"] == r["actual"] for r in graded)
    average = sum(r["duration_ms"] for r in rows) / len(rows) / 1000
    tokens = sum(r["input_tokens"] + r["output_tokens"] for r in rows)
    accuracy = f"{correct}/{len(graded)}" if graded else "—"
    return (
        f"| {label} | {matches}/{len(rows)} | {len(graded)}/{len(required)} | {accuracy} "
        f"| {average:.3f} | {sum(r['calls'] for r in rows)} | {tokens:,} | {sum(r['missing'] for r in rows)} |"
    )


def describe(row: dict) -> str:
    verdict = VERDICTS[row["actual"]]
    if row.get("validity_blocked"):
        return verdict + "（有效性检查）"
    if row["judged"]:
        return verdict + "（裁决）"
    if row["comparison"] == "conflict":
        return verdict + "（冲突）"
    return verdict


def comparison_report(before: Path = BASELINE, after: Path = OUTPUT) -> str:
    cases = read_records(DATA / "cases.jsonl", Case)
    old, new = load_trial(before, cases), load_trial(after, cases)
    models = {r["model"] for trial in (old, new) for r in trial.values()}
    if len(models) != 1:
        raise ValueError("模型不同，不能合并为同模型对照")
    lines = [
        "# PopQuiz 客观题有效性检查对照实验", "",
        f"模型 {models.pop()}。每组使用相同的 {len(PILOT)} 道固定题，每题每轮一次。直接判分组未改动。",
        "", "## 分组结果", "",
        "| 策略与轮次 | 符合预期 | 应判题覆盖 | 已判准确 | 平均秒数 | 调用次数 | 已知 Token | 未知用量次数 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for group in GROUPS:
        for phase, trial in (("前", old), ("后", new)):
            rows = [trial[group, sample] for sample in PILOT]
            lines.append(summary_line(f"{LABELS[group]} · {phase}", rows))
    lines.extend(["", "## 用量变化（后减前）", ""])
    for group in GROUPS:
        baseline = [old[group, sample] for sample in PILOT]
        current = [new[group, sample] for sample in PILOT]
        if any(r["missing"] for r in baseline + current):
            lines.append(f"- {LABELS[group]}有用量缺失，跳过差值计算。")
            continue
        previous = sum(r["input_tokens"] + r["output_tokens"] for r in baseline)
        delta = sum(r["input_tokens"] + r["output_tokens"] for r in current) - previous
        percent = f"（{delta / previous:+.2%}）" if previous else ""
        lines.append(f"- {LABELS[group]} {delta:+,} Token{percent}")
    lines.extend([
        "", "符合预期包含歧义题暂缓。覆盖率和已判准确率仅考虑应判题。平均耗时含网络与初始化。",
        "", "## 逐题判定（前 → 后）", "",
        "| 编号 | 预期 | 直接判分 | 独立核验 | 按需裁决 |",
        "| --- | --- | --- | --- | --- |",
    ])
    for sample in PILOT:
        columns = [f"{describe(old[g, sample])} → {describe(new[g, sample])}" for g in GROUPS]
        lines.append(f"| {sample} | {VERDICTS[cases[sample].expected]} | " + " | ".join(columns) + " |")
    lines.extend([
        "", "本实验只比较判分流程。题目与候选参考答案固定，不含出题耗时和费用。",
        "样本很少，模型输出和网络耗时存在波动。重复使用开发中已知的歧义题只能检验回归，不能证明泛化效果。", "",
    ])
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        REPORT.write_text(comparison_report(), encoding="utf-8")
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"报告生成失败：{exc}") from exc
    print(REPORT)
