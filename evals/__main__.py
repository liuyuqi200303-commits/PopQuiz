"""运行离线评测，默认展示全部偏差，--strict 要求全部符合预期。"""

import argparse

from .dataset import load_dataset
from .runner import evaluate, metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--category", help="只评测指定类别")
    parser.add_argument("--strict", action="store_true", help="存在任何偏差时返回非零退出码")
    args = parser.parse_args()
    pairs = load_dataset()
    results = [evaluate(case, reply) for case, reply in pairs if not args.category or case.category == args.category]
    if not results:
        parser.error("没有匹配的类别")
    print(f"离线回放 | {len(results)} 条 | 无真实模型调用，不能推断模型准确率或成本")
    for label, (count, total) in metrics(results).items():
        percent = f"{count / total:.2%}" if total else "无样本"
        print(f"{label}  {count}/{total}  {percent}")
    print(f"本地流程平均耗时 {sum(r.duration_ms for r in results) / len(results):.1f} ms")
    failures = [r for r in results if not r.passed]
    print(f"偏差 {len(failures)} 条")
    for result in failures:
        route = "" if result.route_ok else "（裁决路由不符）"
        print(f"{result.case.id} {result.case.category}  {result.case.expected} -> {result.actual}{route}")
    return int(any(r.actual == "error" or not r.route_ok for r in results) or (args.strict and bool(failures)))


if __name__ == "__main__":
    raise SystemExit(main())
