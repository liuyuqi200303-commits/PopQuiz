import { useEffect, useState } from "react";
import { settingsFetch } from "./api";
import { accuracyLabel, levels, topicList } from "./profile";
import type { KnowledgeProfile, Mastery, TopicProfile } from "./profile";
import "./profile.css";

const filters = { all: "全部", ...levels };
const trends = { up: "↑ 上升", down: "↓ 下降", stable: "→ 持平" };

function TopicRow({ item }: { item: TopicProfile }) {
  return (
    <li className="profile-row" data-level={item.mastery}>
      <div>
        <strong>{item.topic}</strong>
        <small>{[item.goal, item.focus].filter(Boolean).join(" / ")}</small>
      </div>
      <div>
        <div className="profile-score">
          <span>{levels[item.mastery]}</span>
          <span>近 {item.recent_attempts} 次 · {accuracyLabel(item.recent_accuracy)}</span>
        </div>
        <div className="profile-track" aria-hidden="true">
          <div style={{ width: item.recent_accuracy * 100 + "%" }} />
        </div>
      </div>
      <div>
        {item.trend ? trends[item.trend] : "趋势待观察"}
        <small>累计答对 {item.correct} / {item.attempts} 次</small>
      </div>
      <small>最近练习<br />{new Date(item.last_practiced_at).toLocaleDateString("zh-CN")}</small>
    </li>
  );
}

function TopicPanel({ topics }: { topics: TopicProfile[] }) {
  const [query, setQuery] = useState("");
  const [level, setLevel] = useState<Mastery | "all">("all");
  const { counts, rows } = topicList(topics, query, level);
  return (
    <section className="panel profile-details">
      <div className="profile-heading">
        <h2>知识点明细</h2>
        <input type="search" value={query} onChange={event => setQuery(event.target.value)}
               aria-label="搜索目标、方向或知识点" placeholder="搜索目标、方向或知识点" />
      </div>
      <div className="profile-filters" role="group" aria-label="按掌握程度筛选">
        {(Object.keys(filters) as (keyof typeof filters)[]).map(key =>
          <button key={key} className="secondary" aria-pressed={key === level}
                  onClick={() => setLevel(key)}>{filters[key]} {counts[key]}</button>)}
      </div>
      <p>按目标和方向分组，薄弱项优先。掌握程度取最近 20 次，少于 5 次暂不评级。趋势比较最近 5 次与此前 5 次的正确率。</p>
      {rows.length ? <ul>{rows.map(item =>
        <TopicRow key={JSON.stringify([item.goal, item.focus, item.topic])} item={item} />
      )}</ul> : <p role="status">没有匹配的知识点。<button className="secondary"
        onClick={() => { setQuery(""); setLevel("all"); }}>清除筛选</button></p>}
    </section>
  );
}

export function ProfilePage() {
  const [profile, setProfile] = useState<KnowledgeProfile | null>(null);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      setLoading(true);
      setFailed(false);
      try {
        const response = await settingsFetch("/v1/settings/history/profile", { signal });
        if (!response.ok) throw new Error();
        const data: KnowledgeProfile = await response.json();
        if (!signal.aborted) setProfile(data);
      } catch {
        if (!signal.aborted) setFailed(true);
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [revision]);

  return (
    <div className="profile">
      <section className="intro profile-heading">
        <div>
          <h1>知识画像</h1>
          <p>只统计有明确正误的客观题和代码提交。同一次作答关联多个知识点时，总览只计一次。</p>
        </div>
        <button className="secondary" disabled={loading} onClick={() => setRevision(n => n + 1)}>
          {loading ? "加载中…" : failed ? "重试" : "刷新"}
        </button>
      </section>
      {failed && <p role="alert" className="error">加载失败，请重试。{profile && "当前显示上次加载的数据。"}</p>}
      {profile && <>
        <dl className="panel profile-summary" aria-label="全部学习目标总览">
          <div><dt>全部有效作答</dt><dd>{profile.graded_attempts}</dd></div>
          <div><dt>答对次数</dt><dd>{profile.correct}</dd></div>
          <div><dt>总体正确率</dt><dd>{accuracyLabel(profile.accuracy)}</dd></div>
        </dl>
        {profile.topics.length ? <TopicPanel topics={profile.topics} /> :
          <p className="panel">{profile.graded_attempts
            ? "已有有效作答，但没有知识点标签，暂时只能显示总览。"
            : "还没有有效作答。完成客观题或代码题后，回到这里刷新即可查看画像。"}</p>}
      </>}
    </div>
  );
}
