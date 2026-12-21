import { useEffect, useState } from "react";
import { getDailyPlan } from "./api";
import type { DailyPlan } from "./api";

export function LearningPlan({ answering }: { answering: boolean }) {
  const [plan, setPlan] = useState<DailyPlan | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const refresh = () => setRevision(n => n + 1);
    window.addEventListener("focus", refresh);
    const timer = window.setInterval(refresh, 60000);
    return () => {
      window.removeEventListener("focus", refresh);
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void getDailyPlan(signal).then(result => {
      if (signal.aborted) return;
      setPlan(result);
      setFailed(!result);
    }).catch(() => {
      if (!signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [answering, revision]);

  return (
    <section className="daily-plan" aria-label="今日学习计划">
      <div className="plan-title">
        <h2>今日学习计划</h2>
        <button className="secondary" onClick={() => setRevision(n => n + 1)}>刷新</button>
      </div>
      {failed ? <p role="alert">计划加载失败，请刷新重试。</p> : !plan ? <p>正在读取计划…</p> : <>
        <p>{plan.goal} · {plan.focus}</p>
        <div className="plan-title">
          <strong>已提交 {plan.submitted} / {plan.target} 题</strong>
          <span>约 {plan.daily_minutes} 分钟</span>
        </div>
        <progress aria-label="今日练习进度" value={Math.min(plan.submitted, plan.target)} max={plan.target} />
        {plan.submitted >= plan.target ? <p>今日目标已完成，提醒仍按原设置继续。</p> : <>
          <strong>接下来建议练习</strong>
          <ul>
            {plan.remaining_review.map(item =>
              <li key={JSON.stringify([item.topic, item.difficulty])}>
                {item.topic} · {item.difficulty} · {item.count} 题
              </li>)}
            {plan.remaining_general > 0 && <li>方向综合练习 · {plan.remaining_general} 题</li>}
          </ul>
        </>}
        <small>{plan.day} · 按服务端日期统计，跳过不计。复习建议根据知识画像更新，已排队的题保持不变。</small>
      </>}
    </section>
  );
}
