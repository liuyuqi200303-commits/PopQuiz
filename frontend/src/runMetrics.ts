export interface MetricStep {
  status: "running" | "completed" | "failed";
  role: string | null;
  outcome: string | null;
  duration_ms: number;
}

interface MetricRun extends MetricStep {
  steps: MetricStep[];
}

const agents = { author: "出题", solver: "独立解题", judge: "裁决", reviewer: "点评" };

export function rate(count: number, total: number) {
  return total ? (100 * count / total).toLocaleString("zh-CN", { maximumFractionDigits: 1 }) + "%" : "—";
}

// 仅使用已结束任务，避免同一任务尚未执行的分支拉低比例。
export function summarizeRuns(runs: MetricRun[]) {
  const finished = runs.filter(run => run.status !== "running");
  const generations = finished.filter(run => run.role === "generation");
  const checks = finished.filter(run => run.role === "verification");
  const steps = finished.flatMap(run => run.steps);
  const comparisons = steps.filter(step => step.role === "comparison" && step.status === "completed");
  const judgments = steps.filter(step => step.role === "judge");
  const triggered = checks.filter(run => run.steps.some(step => step.role === "judge"));
  const generated = generations.filter(run => run.status === "completed" && run.outcome !== "fallback");
  const conflicts = comparisons.filter(step => step.outcome === "conflict");
  const resolved = judgments.filter(step => step.outcome === "resolved");

  const rates = [
    { label: "AI 出题成功率", count: generated.length, total: generations.length, unit: "出题批次" },
    { label: "答案冲突率", count: conflicts.length, total: comparisons.length, unit: "已完成比较" },
    { label: "裁决触发率", count: triggered.length, total: checks.length, unit: "客观题核验" },
    { label: "裁决有结论率", count: resolved.length, total: judgments.length, unit: "裁决尝试" },
  ];

  const rows = Object.entries(agents).map(([role, name]) => {
    const attempts = steps.filter(step => step.role === role);
    const total = attempts.length;
    const failed = attempts.filter(step => step.status === "failed").length;
    const elapsed = attempts.reduce((sum, step) => sum + step.duration_ms, 0);
    return { name, total, failed, average: total ? Math.round(elapsed / total) : null };
  });
  return {
    rates, rows,
    finished: finished.length,
    failures: finished.filter(run => run.status === "failed").length,
    fallbacks: generations.filter(run => run.outcome === "fallback").length,
    uncertain: comparisons.filter(step => step.outcome === "uncertain").length,
    unresolved: judgments.filter(step => step.outcome === "unresolved").length,
  };
}
