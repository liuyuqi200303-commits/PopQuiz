"""配对评测。无参数仅检查数据和读取结果，--live 才发起模型请求。"""

import argparse
import json
from unittest.mock import patch

from backend.app.domain.routing import RoutingDecision
from backend.app.integrations.bailian import BailianReviewer
from backend.app.services.practice import PracticeService
from .dataset import DATA, Case, read_records
from .live import OUTPUT, run_one
from .report import describe, summary_line

RESULTS = OUTPUT.with_name("routing-v1.jsonl")
GROUPS = ("baseline", "routed")


def report(cases: list[Case], rows: list[dict]) -> str:
    paired = {(row["id"], row["group"]): row for row in rows}
    keys = {(case.id, group) for case in cases for group in GROUPS}
    if set(paired) != keys or len(rows) != len(keys):
        raise ValueError("两组结果缺失或重复")
    lines = [
        "# PopQuiz 判分路由对照实验", "",
        "qwen4-max，每题每组一次，交替执行。题干与参考固定，不含出题成本。",
        "", "| 分组 | 符合预期 | 应判覆盖 | 已判准确 | 平均秒数 | 调用 | 已知 Token | 未知用量次数 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    details = ["", "| 题号 | 路径 | 完整核验 | 智能路由 | Token 前 → 后 |",
               "| --- | --- | --- | --- | ---: |"]
    for case in cases:
        before, after = (paired[case.id, group] for group in GROUPS)
        if any(r["expected"] != case.expected for r in (before, after)):
            raise ValueError(f"{case.id} 预期标签不同")
        path = " → ".join(after["routes"])
        usage = " → ".join("未知" if r["missing"] else str(r["input_tokens"] + r["output_tokens"])
                           for r in (before, after))
        details.append(f"| {case.id} | {path} | {describe(before)} | {describe(after)} | {usage} |")
    savings = []
    for route, label in (("", "全部"), ("local", "本地计算"), ("quick", "轻量入口"), ("verify", "完整核验入口")):
        ids = [c.id for c in cases if not route or paired[c.id, "routed"]["routes"][0] == route]
        totals = []
        for group, name in zip(GROUPS, ("对照", "路由"), strict=True):
            batch = [paired[sample, group] for sample in ids]
            lines.append(summary_line(f"{label} · {name}", batch))
            totals.append(None if any(r["missing"] for r in batch) else
                          sum(r["input_tokens"] + r["output_tokens"] for r in batch))
        old, new = totals
        if old and new is not None:
            savings.append(f"- {label} Token 节省率 {(old - new) / old:.2%}")
    lines.extend(["", *savings, *details, "",
                  "轻量入口包括升级任务，负节省率表示消耗增加。各路径等量抽样，不能直接推算日常使用成本。",
                  "符合预期包含歧义题暂缓。耗时包含初始化和网络波动。", ""])
    return "\n".join(lines)


def samples() -> list[Case]:
    cases = read_records(DATA / "routing.jsonl", Case)
    original = read_records(DATA / "cases.jsonl", Case)
    questions = {item.question for item in cases.values()}
    if len(questions) != 12 or len(cases) != 12 or cases.keys() & original.keys():
        raise ValueError("需要 12 道独立的新题")
    if questions & {item.question for item in original.values()}:
        raise ValueError("题干与旧评测集重复")
    return list(cases.values())


def measure(group: str, service: PracticeService, case: Case) -> dict:
    if group == "baseline":
        # 仅在独立、串行的评测进程中替换入口决策，后续步骤和生产流程一致。
        full = RoutingDecision("verify", "对照组完整核验")
        with patch("backend.app.workflows.review.select_route", return_value=full):
            return run_one(group, service, case)
    return run_one(group, service, case)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="真实调用百炼并消耗额度")
    args = parser.parse_args()
    cases = samples()
    rows = [json.loads(line) for line in RESULTS.read_text(encoding="utf-8").splitlines()] if RESULTS.exists() else []
    done = {(row["id"], row["group"]) for row in rows}
    if len(done) != len(rows) or any(row["model"] != "qwen4-max" for row in rows):
        parser.error("记录重复或模型不一致")
    if args.live:
        model = BailianReviewer(model="qwen4-max", attempts=1)
        if not model.api_key:
            parser.error("缺少百炼密钥")
        service = PracticeService(model)
        RESULTS.parent.mkdir(parents=True, exist_ok=True)
        with RESULTS.open("a", encoding="utf-8") as output:
            for index, case in enumerate(cases):
                for group in (GROUPS if index % 2 == 0 else GROUPS[::-1]):
                    if (case.id, group) in done:
                        continue
                    row = measure(group, service, case)
                    output.write(json.dumps(row) + "\n")
                    output.flush()
                    rows.append(row)
                    print(case.id, group, row["actual"], flush=True)
    print(f"{len(cases)} 道题，已完成 {len(rows)} 条记录")
    if len(rows) == len(cases) * len(GROUPS):
        RESULTS.with_suffix(".md").write_text(report(cases, rows), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
