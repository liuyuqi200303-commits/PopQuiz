export interface MetricStep {
  status: "running" | "completed" | "failed";
  role: string | null;
  outcome: string | null;
  duration_ms: number;
}

export const routeLabels = {
  local: "本地计算", quick: "轻量核验", verify: "完整核验",
  rubric: "开放题点评", direct: "直接点评", abstain: "本地暂缓",
};

export interface RouteEvent {
  route: keyof typeof routeLabels;
  reason: string;
}

interface RoutedRun {
  status: MetricStep["status"];
  routes?: RouteEvent[];
  usage: { calls: number; input_tokens: number; output_tokens: number; missing: number };
}

// 按完整路径分组，升级前后的用量都归到同一次任务。
export function summarizeRoutes(runs: RoutedRun[]) {
  const groups = new Map<string, { count: number; calls: number; tokens: number; missing: number }>();
  let total = 0, quick = 0, upgraded = 0, verified = 0;
  for (const { status, routes, usage } of runs) {
    if (status === "running" || !routes?.length) continue;
    total++;
    if (routes[0].route === "quick") {
      quick++;
      if (routes.some(item => item.route === "verify")) upgraded++;
    }
    if (routes.some(item => item.route === "verify")) verified++;
    const path = routes.map(item => routeLabels[item.route]).join(" → ");
    const row = groups.get(path) ?? { count: 0, calls: 0, tokens: 0, missing: 0 };
    row.count++;
    row.calls += usage.calls;
    row.tokens += usage.input_tokens + usage.output_tokens;
    row.missing += usage.missing;
    groups.set(path, row);
  }
  const rows = Array.from(groups, ([path, row]) => ({
    path, ...row, average: row.missing ? null : Math.round(row.tokens / row.count),
  })).sort((a, b) => b.count - a.count);
  return { total, quick, upgraded, verified, rows };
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
