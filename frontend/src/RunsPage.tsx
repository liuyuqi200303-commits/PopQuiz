import { useEffect, useState } from "react";
import { settingsFetch } from "./api";
import { rate, summarizeRuns, type MetricStep } from "./runMetrics";

const labels = { running: "进行中", completed: "已完成", failed: "失败" };

interface Usage {
  calls: number;
  missing: number;
  input_tokens: number;
  output_tokens: number;
}

interface Step extends MetricStep {
  usage: Usage;
  name: string;
  detail: string;
}

interface Run extends Step {
  id: string;
  created_at: string;
  steps: Step[];
}

function duration(ms: number) {
  if (ms < 1) return "< 1 ms";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(2)} 秒`;
}

function usageText(usage: Usage) {
  const { calls, missing, input_tokens, output_tokens } = usage;
  if (!calls) return "未调用聊天模型";
  const count = `调用 ${calls} 次`;
  if (missing === calls) return `${count} · 用量未知`;
  const total = (input_tokens + output_tokens).toLocaleString();
  const extra = missing ? ` · 另有 ${missing} 次用量未知` : "";
  return `${count} · ${total} Token（输入 ${input_tokens} / 输出 ${output_tokens}）${extra}`;
}

function UsageSummary({ runs }: { runs: Run[] }) {
  const totals: Usage = { calls: 0, missing: 0, input_tokens: 0, output_tokens: 0 };
  for (const { usage } of runs) {
    totals.calls += usage.calls;
    totals.missing += usage.missing;
    totals.input_tokens += usage.input_tokens;
    totals.output_tokens += usage.output_tokens;
  }
  return <div className="panel usage-summary">
    <strong>当前筛选 · {runs.length} 项任务</strong>
    <span>{usageText(totals)}</span>
    <small>仅统计聊天模型，重试按次计入。Token 只汇总已返回的用量，实际费用以服务商账单为准。</small>
  </div>;
}

function RunOverview({ runs }: { runs: Run[] }) {
  const stats = summarizeRuns(runs);
  return <section className="panel run-overview" aria-label="运行概览">
    <h2>运行概览 · 已结束 {stats.finished} 项</h2>
    <div className="run-rates">
      {stats.rates.map(({ label, count, total, unit }) => <div key={label}>
        {label}
        <strong>{rate(count, total)}</strong>
        <small>{count} / {total} · {unit}</small>
      </div>)}
    </div>
    <p>任务失败 {stats.failures} 次 · 回退内置题 {stats.fallbacks} 次 · 无法确认等价 {stats.uncertain} 次 · 裁决无结论 {stats.unresolved} 次</p>
    <details>
      <summary>各 Agent 执行成功率与平均耗时</summary>
      <table>
        <thead><tr><th>角色</th><th>执行</th><th>失败</th><th>成功率</th><th>平均耗时</th></tr></thead>
        <tbody>{stats.rows.map(({ name, total, failed, average }) => <tr key={name}>
          <th scope="row">{name}</th><td>{total}</td><td>{failed}</td>
          <td>{rate(total - failed, total)}</td><td>{average === null ? "—" : duration(average)}</td>
        </tr>)}</tbody>
      </table>
      <small>步骤正常返回即执行成功，平均耗时含失败和重试。裁决有结论表示采用了一份答案，不能据此判断答案准确率。</small>
    </details>
    <small>概览覆盖最近 100 项任务中的已结束任务。下方筛选仅影响用量和明细。</small>
  </section>;
}

function RunRow({ run }: { run: Run }) {
  return <details className="panel run-row">
    <summary>
      <time dateTime={run.created_at}>{new Date(run.created_at).toLocaleTimeString("zh-CN")}</time>
      <strong>{run.name}</strong>
      <span className="run-result">{run.detail || `${run.steps.length} 个步骤`}</span>
      <span className={run.status}>{labels[run.status]}</span>
      <span>{duration(run.duration_ms)}</span>
      <small className="run-usage">{usageText(run.usage)}</small>
    </summary>
    {run.steps.length === 0 ? <p>此任务仅记录总耗时。</p> :
      <ol>
        {run.steps.map((step, index) => <li key={index}>
          <div>
            <strong>{step.name}</strong>
            {step.detail && <small>{step.detail}</small>}
            {step.usage.calls > 0 && <small>{usageText(step.usage)}</small>}
          </div>
          <span className={step.status}>{labels[step.status]}</span>
          <span>{duration(step.duration_ms)}</span>
        </li>)}
      </ol>}
  </details>;
}

export function RunsPage() {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [filter, setFilter] = useState("all");

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        const response = await settingsFetch("/v1/settings/runs", { signal: controller.signal });
        if (!response.ok) throw new Error();
        const data: Run[] = await response.json();
        if (!controller.signal.aborted) {
          setRuns(data);
          setFailed(false);
        }
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, 3000);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, []);

  const visible = runs?.filter(run => filter === "all" || run.status === filter);
  return <section className="runs">
    <div className="intro">
      <h1>Agent 运行记录</h1>
      <p>自动更新最近 100 次任务，后台重启后清空。总耗时包含嵌套步骤，展开可查看执行顺序。</p>
    </div>
    {runs && runs.length > 0 && <RunOverview runs={runs} />}
    <div className="run-filters" aria-label="按状态筛选">
      {Object.entries({ all: "全部", ...labels }).map(([value, label]) =>
        <button key={value} aria-pressed={filter === value} className={filter === value ? "" : "secondary"}
                onClick={() => setFilter(value)}>{label}</button>)}
    </div>
    {failed && <p className="error" role="alert">运行记录刷新失败，正在重试。</p>}
    {!failed && !runs && <p>正在读取记录…</p>}
    {visible?.length === 0 && !failed && <p className="panel">
      {runs?.length ? "没有符合条件的任务。" : "暂无记录。获取推荐方向、生成题目或提交点评后，任务会显示在这里。"}
    </p>}
    {visible && visible.length > 0 && <UsageSummary runs={visible} />}
    {visible?.map(run => <RunRow key={run.id} run={run} />)}
  </section>;
}
