import assert from "node:assert/strict";
import test from "node:test";
import { rate, summarizeRoutes, summarizeRuns } from "../src/runMetrics.ts";

function routed(routes, calls, tokens, missing = 0, status = "completed") {
  return { status, routes: routes.map(route => ({ route })),
    usage: { calls, input_tokens: tokens, output_tokens: calls, missing } };
}

test("升级按完整路径计一次，不重复累加任务与调用", () => {
  const stats = summarizeRoutes([
    routed(["local"], 0, 0), routed(["quick"], 1, 120),
    routed(["quick", "verify"], 3, 400), routed(["verify"], 1, 300),
    routed(["quick"], 1, 12, 0, "running"), routed([], 4, 600),
  ]);
  assert.deepEqual([stats.total, stats.quick, stats.upgraded, stats.verified], [4, 2, 1, 2]);
  assert.equal(stats.rows.reduce((sum, row) => sum + row.calls, 0), 5);
  assert.equal(stats.rows.find(row => row.path.includes("→")).tokens, 403);
  assert.equal(stats.rows.find(row => row.path === "本地计算").average, 0);
});

test("失败任务保留已知用量，未知用量不作为零计算平均值", () => {
  const { rows } = summarizeRoutes([
    routed(["verify"], 1, 300), routed(["verify"], 2, 100, 1, "failed"),
  ]);
  assert.equal(rows[0].tokens, 403);
  assert.equal(rows[0].average, null);
  assert.equal(rows[0].count, 2);
});

function step(role, outcome = null, status = "completed", duration_ms = 100) {
  return { role, outcome, status, duration_ms };
}

function check(steps, status = "completed") {
  return { ...step("verification", null, status), steps };
}

test("无样本与零成功率分开显示，进行中的任务不参与统计", () => {
  const stats = summarizeRuns([check([step("solver")], "running")]);
  assert.equal(stats.finished, 0);
  assert.equal(stats.rows.find(row => row.name === "独立解题").average, null);
  assert.equal(rate(0, 0), "—");
  assert.equal(rate(0, 3), "0%");
});

test("按批次统计出题，回退和失败都不计成功", () => {
  const stats = summarizeRuns([
    { ...step("generation"), steps: [step("author")] },
    { ...step("generation", "fallback"), steps: [] },
    { ...step("generation", null, "failed"), steps: [] },
  ]);
  assert.equal(stats.rates[0].count, 1);
  assert.equal(stats.rates[0].total, 3);
  assert.equal(stats.fallbacks, 1);
  assert.equal(stats.failures, 1);
});

test("求解失败、无法比较、裁决异常和无结论使用各自分母", () => {
  const conflict = step("comparison", "conflict");
  const stats = summarizeRuns([
    check([step("solver", null, "failed")], "failed"),
    check([step("comparison", "agree")]),
    check([step("comparison", "uncertain")]),
    check([conflict, step("judge", "resolved")]),
    check([conflict, step("judge", "unresolved")]),
    check([conflict, step("judge", null, "failed", 400)], "failed"),
  ]);
  assert.deepEqual(stats.rates.slice(1).map(item => [item.count, item.total]), [[3, 5], [3, 6], [1, 3]]);
  assert.equal(stats.uncertain, 1);
  assert.equal(stats.unresolved, 1);
  assert.deepEqual(stats.rows.find(row => row.name === "裁决"), {
    name: "裁决", total: 3, failed: 1, average: 200,
  });
});
