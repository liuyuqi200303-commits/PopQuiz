import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { getSettings, revealQuestion, saveSettings, stopBackground, suggestDirections } from "./api";
import type { ScheduleStatus, Settings } from "./api";
import { DirectionPicker } from "./DirectionPicker";
import { HistoryPage } from "./HistoryPage";
import { ProfilePage } from "./ProfilePage";
import { LearningPlan } from "./LearningPlan";
import { FavoritesPage } from "./FavoritesPage";
import { FlashcardBuilder } from "./FlashcardBuilder";
import { NotesPage } from "./NotesPage";
import { RuntimeStatus } from "./RuntimeStatus";
import { RunsPage } from "./RunsPage";

const phaseLabel = {
  paused: "已暂停",
  needs_direction: "待选择学习方向",
  needs_confirmation: "待保存设置",
  preparing: "正在准备题目",
  waiting: "等待下一题",
  answering: "桌面题目已弹出",
  error: "出题遇到问题",
};

function countdown(seconds: number | null): string {
  if (seconds === null) return "—";
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

export function App({ account, modelKey }: {
  account?: { username: string; logout: () => Promise<void> };
  modelKey: ReactNode;
}) {
  const [page, setPage] = useState<"settings" | "history" | "profile" | "favorites" | "notes" | "runs">("settings");
  const [status, setStatus] = useState<ScheduleStatus | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [busy, setBusy] = useState(false);
  const [closed, setClosed] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [online, setOnline] = useState(true);
  const [directions, setDirections] = useState<string[]>([]);
  const [custom, setCustom] = useState(false);
  const [directionLoading, setDirectionLoading] = useState(false);
  const [directionError, setDirectionError] = useState("");
  const [windowError, setWindowError] = useState("");
  const directionRequest = useRef<AbortController | null>(null);
  const supportsDirections = typeof status?.settings.focus === "string";
  const skills = status?.available_skills ?? [];
  const skill = skills.find(item => item.id === settings?.exercise_type);
  const needsDirection = skill?.needs_direction ?? true;

  useEffect(() => {
    if (closed) return;
    let active = true;
    let timer: number;
    async function refresh() {
      try {
        const next = await getSettings();
        if (active) {
          setStatus(next);
          setSettings(previous => previous ?? { ...next.settings, focus: next.settings.focus ?? "" });
          setOnline(true);
        }
      } catch {
        if (active) setOnline(false);
      } finally {
        if (active) timer = window.setTimeout(refresh, 2000);
      }
    }
    void refresh();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [closed]);

  function change(update: Partial<Settings>) {
    setSettings(previous => previous ? { ...previous, ...update } : previous);
    setMessage("");
    setError("");
  }

  function changeGoal(goal: string) {
    directionRequest.current?.abort();
    directionRequest.current = null;
    setDirectionLoading(false);
    setDirections([]);
    setCustom(false);
    setDirectionError("");
    change({ goal, focus: "" });
  }

  async function recommend() {
    const goal = settings?.goal.trim();
    if (!goal || directionRequest.current) return;
    const controller = new AbortController();
    directionRequest.current = controller;
    setDirectionLoading(true);
    setDirectionError("");
    try {
      const options = await suggestDirections(goal, controller.signal);
      if (!controller.signal.aborted) setDirections(options);
    } catch (cause) {
      if (!controller.signal.aborted) {
        setDirectionError(cause instanceof Error ? cause.message : "获取推荐失败，可填写自定义方向。");
      }
    } finally {
      if (directionRequest.current === controller) {
        directionRequest.current = null;
        setDirectionLoading(false);
      }
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!settings) return;
    if (settings.enabled && needsDirection && !settings.goal.trim()) {
      setError("开启提醒前，请填写学习目标。");
      return;
    }
    if (settings.enabled && needsDirection && !settings.focus.trim()) {
      setError("开启提醒前，请选择推荐方向或填写自定义方向。");
      return;
    }
    if (settings.min_minutes > settings.max_minutes) {
      setError("最短间隔不能大于最长间隔。");
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await saveSettings(settings);
      setStatus(result);
      setSettings(result.settings);
      setMessage(result.settings.enabled ? "设置已保存。题目就绪后按设定间隔提醒。" : "已保存，提醒已暂停。");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败，请重试。");
    } finally {
      setBusy(false);
    }
  }

  async function exit() {
    if (!window.confirm("退出后将停止桌面弹题，并关闭当前练习弹窗。确定退出吗？")) return;
    setError("");
    try {
      await stopBackground();
      setClosed(true);
      setMessage("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "退出失败，请重试。");
    }
  }

  async function restoreWindow() {
    setWindowError("");
    try {
      await revealQuestion();
    } catch (cause) {
      setWindowError(cause instanceof Error ? cause.message : "未能找回答题窗口。");
    }
  }

  return (
    <>
      <header className="topbar">
        <div className="shell header-content">
          <div className="brand"><span className="mark" aria-hidden="true">P</span>PopQuiz</div>
          <nav className="page-nav" aria-label="页面">
            <button aria-current={page === "settings" ? "page" : undefined} onClick={() => setPage("settings")}>
              练习设置
            </button>
            <button aria-current={page === "history" ? "page" : undefined} onClick={() => setPage("history")}
                    disabled={status === null || closed}>学习历史</button>
            <button aria-current={page === "profile" ? "page" : undefined} onClick={() => setPage("profile")}
                    disabled={status === null || closed}>知识画像</button>
            <button aria-current={page === "favorites" ? "page" : undefined} onClick={() => setPage("favorites")}
                    disabled={status === null || closed}>收藏夹</button>
            <button aria-current={page === "notes" ? "page" : undefined} onClick={() => setPage("notes")}
                    disabled={status === null || closed}>本地笔记</button>
            <button aria-current={page === "runs" ? "page" : undefined} onClick={() => setPage("runs")}
                    disabled={status === null || closed}>运行记录</button>
          </nav>
          {account ? <div className="local"><span>{account.username}</span>
            <button type="button" className="secondary" onClick={() => void account.logout()}>退出登录</button>
          </div> : <span className="local"><span className={online && !closed ? "dot" : "dot off"} />本机服务</span>}
        </div>
      </header>
      <main className="shell">
        {page === "runs" && <RunsPage />}
        {page === "notes" && <NotesPage />}
        {page === "favorites" && <FavoritesPage />}
        {page === "history" && <HistoryPage />}
        {page === "profile" && <ProfilePage />}
        {page === "settings" && <>
        <section className="intro">
          <h1>练习设置</h1>
          <p>选定学习方向和提醒间隔，PopQuiz 会在桌面上自动弹题。</p>
        </section>
        <div className="workspace">
          <section aria-label="提醒规则" className="panel settings-panel">
            {settings ? (
              <form onSubmit={save}>
                {skills.length > 0 && (
                  <label className="exercise-type" htmlFor="exercise-type">练习类型
                    <select id="exercise-type" disabled={closed || busy}
                            value={settings.exercise_type ?? "standard"}
                            onChange={event => change({ exercise_type: event.target.value })}>
                      {skills.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
                    </select>
                  </label>
                )}
                {skill?.instruction && <p className="message">{skill.instruction}</p>}
                {settings.exercise_type === "flashcard" && <FlashcardBuilder disabled={closed || busy || !online} />}
                {skill?.presentation === "code" && status?.code_topics && (
                  <label className="exercise-type" htmlFor="code-topic">练习专题
                    <select id="code-topic" disabled={closed || busy}
                            value={settings.code_topic ?? "random"}
                            onChange={event => change({ code_topic: event.target.value })}>
                      {status.code_topics.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                    </select>
                  </label>
                )}
                {needsDirection && <>
                <label htmlFor="goal">学习目标</label>
                <textarea
                  id="goal" maxLength={160} value={settings.goal} rows={3}
                  placeholder="例如，两周练习雅思口语 Part 1"
                  disabled={closed || busy} onChange={event => changeGoal(event.target.value)}
                />
                {status && !supportsDirections && <p className="error upgrade">
                  请退出后台并重新打开 PopQuiz，然后刷新此页使用学习方向设置。
                </p>}
                <DirectionPicker
                  options={directions} focus={settings.focus}
                  customSelected={custom || Boolean(settings.focus && !directions.includes(settings.focus))}
                  disabled={closed || busy || !supportsDirections}
                  canSuggest={online && Boolean(settings.goal.trim())}
                  loading={directionLoading} error={directionError}
                  onSuggest={recommend}
                  onSelect={focus => { setCustom(false); change({ focus }); }}
                  onCustom={focus => { setCustom(true); change({ focus }); }}
                />
                {settings.daily_minutes !== undefined && <>
                  <label className="daily-budget">每天练习
                    <input type="number" required min={3} max={180} disabled={closed || busy}
                           value={settings.daily_minutes || ""}
                           onChange={event => change({ daily_minutes: Number(event.target.value) })} />
                    分钟
                  </label>
                  <p className="budget-hint">按每题约 3 分钟估算。保存后更新今日计划，不限制弹题次数。</p>
                </>}
                </>}
                {status?.fixed_interval_seconds != null && (
                  <p className="message">测试模式启用。题目就绪后倒计时 {status.fixed_interval_seconds} 秒，关闭当前弹窗后重新计时。</p>
                )}
                <fieldset className="frequency" disabled={closed || busy || status?.fixed_interval_seconds != null}>
                  <legend>随机间隔</legend>
                  <div className="range">
                    <label><span>最短</span><span className="unit"><input
                      type="number" min={1} max={120} required value={settings.min_minutes || ""}
                      onChange={event => change({ min_minutes: Number(event.target.value) })}
                    />分钟</span></label>
                    <label><span>最长</span><span className="unit"><input
                      type="number" min={1} max={120} required value={settings.max_minutes || ""}
                      onChange={event => change({ max_minutes: Number(event.target.value) })}
                    />分钟</span></label>
                  </div>
                </fieldset>
                {(skill?.uses_notes ?? true) && typeof status?.settings.hybrid_retrieval === "boolean" && (
                  <label className="toggle retrieval-toggle">
                    <span><strong>混合检索笔记</strong><small>需要向百炼发送学习方向和待建立索引的笔记片段。向量暂不可用时会改用关键词。</small></span>
                    <input type="checkbox" role="switch" checked={settings.hybrid_retrieval ?? false}
                           disabled={closed || busy} onChange={event => change({ hybrid_retrieval: event.target.checked })} />
                  </label>
                )}
                <label className="toggle">
                  <span><strong>启用桌面弹题</strong><small>{account ? "在本机启动桌面端并登录同一账号后即可关闭网页" : "保存后即可关闭此页"}</small></span>
                  <input type="checkbox" role="switch" checked={settings.enabled} disabled={closed || busy}
                         onChange={event => change({ enabled: event.target.checked })} />
                </label>
                <div className="form-footer">
                  <button type="submit" disabled={busy || closed || !online || !supportsDirections}>{busy ? "正在保存" : "保存设置"}</button>
                  <span className={error ? "error" : "message"} role={error ? "alert" : "status"}>
                    {error || message}
                  </span>
                </div>
              </form>
            ) : <p role="status">{online ? "正在读取设置…" : "本机服务未连接，请重新启动 PopQuiz。"}</p>}
          </section>
          <aside className="panel status-panel">
            <h2>提醒状态</h2>
            <strong className="phase">{closed ? "后台已退出" : !online ? "本机服务未连接" : status ? phaseLabel[status.phase] : "连接中"}</strong>
            <dl>
              <div><dt>距离下次提醒</dt><dd>{online && !closed ? countdown(status?.seconds_until_due ?? null) : "—"}</dd></div>
              <div><dt>待练题目</dt><dd>{online && !closed && status ? `${status.queued} 题` : "—"}</dd></div>
            </dl>
            {online && !closed && status?.error && <p className="error">{status.error}</p>}
            <div className="status-actions">
              {online && !closed && status?.answer_window_open &&
                <button onClick={restoreWindow}>找回答题窗口</button>}
              {!account && <button className="secondary" onClick={exit} disabled={closed || !online}>退出后台</button>}
            </div>
            {windowError && <p className="error" role="alert">{windowError}</p>}
            {online && !closed && status && needsDirection && status.settings.exercise_type === "standard"
              && status.settings.goal && status.settings.focus && status.settings.daily_minutes &&
              <LearningPlan answering={status.answer_window_open}
                key={JSON.stringify([status.settings.goal, status.settings.focus, status.settings.daily_minutes])} />}
            <RuntimeStatus connected={online && !closed && status !== null} closed={closed}
                           codePractice={!account && skill?.presentation === "code"} shared={Boolean(account)} />
            {online && !closed && status && modelKey}
          </aside>
        </div>
        </>}
      </main>
    </>
  );
}
