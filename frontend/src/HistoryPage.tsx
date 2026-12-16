import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { deleteHistory, readHistory } from "./historyApi";
import type { Attempt, HistoryFilters } from "./historyApi";
import { FavoriteStar } from "./FavoriteStar";
import { NoteSources } from "./NoteSources";
import { confirmFavorite, readFavorites, removeFavorite } from "./favoritesApi";

const EMPTY_FILTERS = { goal: "", from: "", to: "" };
const phase = {
  pending: "等待点评",
  reviewed: "已点评",
  failed: "点评失败",
  skipped: "已跳过",
};
const dateTime = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const objectiveVerdict = { correct: "回答正确", incorrect: "回答错误", unrecognized: "未能识别作答" };

function AttemptDetails({ attempt }: { attempt: Attempt }) {
  return (
    <div className="attempt-details">
      <h3>题目</h3>
      <p>{attempt.question.prompt}</p>
      {attempt.question.kind === "card" ? <>
        <h3>卡片背面</h3><p>{attempt.question.reference}</p>
        <NoteSources sources={attempt.question.sources} />
        {attempt.answer && <p>自评 · {attempt.answer}</p>}
      </> : attempt.question.code_id && attempt.state === "reviewed" ? <>
        <h3>提交的 Python 代码</h3><pre>{attempt.answer}</pre>
        <p>{attempt.review?.code_verdict || "模拟提交，代码未执行。"}</p>
        {attempt.review?.code_verdict && attempt.review.correct_points.length > 0 && <>
          <h3>AI 代码点评</h3>
          <p>{attempt.review.correct_points.join("\n")}</p>
          <ul>{attempt.review.supplement_points.map((point, index) => <li key={index}>{point}</li>)}</ul>
        </>}
        <h3>参考代码</h3><pre>{attempt.question.reference}</pre>
      </> : <>
      {attempt.state !== "skipped" && <><h3>我的回答</h3><p>{attempt.answer}</p></>}
      <h3>{attempt.review?.example_answer ? "示例答案" : attempt.review?.verified_reference ? "参考答案" : "出题时的候选答案"}</h3>
      <p>{attempt.review?.verified_reference || attempt.review?.example_answer || attempt.question.reference}</p>
      <NoteSources sources={attempt.question.sources} evidence={attempt.question.source_evidence}
                   extension={attempt.question.reference_extension} />
      {attempt.review?.confirmation_reason && <p>本题参考答案未核实，未给出正误点评。</p>}
      {attempt.review?.objective_verdict && <p>{objectiveVerdict[attempt.review.objective_verdict]}</p>}
      {attempt.review && !attempt.review.objective_verdict && !attempt.review.confirmation_reason && (
        <>
          <h3>答对的点</h3>
          {attempt.review.correct_points.length > 0
            ? <ul>{attempt.review.correct_points.map((point, index) => <li key={index}>{point}</li>)}</ul>
            : <p>无</p>}
          <h3>{attempt.review.feedback_separated ? "需要改进" : "可补充的点"}</h3>
          {attempt.review.supplement_points.length > 0
            ? <ul>{attempt.review.supplement_points.map((point, index) => <li key={index}>{point}</li>)}</ul>
            : <p>无</p>}
          {Boolean(attempt.review.extension_points?.length) && (
            <><h3>可选拓展</h3><ul>{attempt.review.extension_points?.map((point, index) => <li key={index}>{point}</li>)}</ul></>
          )}
          {attempt.review.feedback_separated && Boolean(attempt.review.weak_topics?.length) && (
            <><h3>练习薄弱点</h3><p>{attempt.review.weak_topics?.join("、")}</p></>
          )}
        </>
      )}
      </>}
    </div>
  );
}

export function HistoryPage() {
  const [draft, setDraft] = useState<HistoryFilters>(EMPTY_FILTERS);
  const [query, setQuery] = useState<HistoryFilters>(EMPTY_FILTERS);
  const [records, setRecords] = useState<Attempt[]>([]);
  const [page, setPage] = useState(0);
  const [more, setMore] = useState(false);
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState<string | null>(null);
  const [favoriteIds, setFavoriteIds] = useState<Set<string> | null>(null);
  const [favoriteBusy, setFavoriteBusy] = useState<string | null>(null);
  const [favoriteError, setFavoriteError] = useState("");

  useEffect(() => {
    let controller: AbortController | null = null;
    function refreshFavorites() {
      controller?.abort();
      const current = new AbortController();
      controller = current;
      void readFavorites(current.signal).then(result => {
        setFavoriteIds(new Set(result.items.map(item => item.attempt_id)));
      }).catch((cause: unknown) => {
        if (!current.signal.aborted) setFavoriteError(cause instanceof Error ? cause.message : "读取收藏失败。");
      });
    }
    if (favoriteBusy === null) {
      refreshFavorites();
      window.addEventListener("focus", refreshFavorites);
    }
    return () => {
      controller?.abort();
      window.removeEventListener("focus", refreshFavorites);
    };
  }, [favoriteBusy]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    void readHistory(query, page, controller.signal).then(result => {
      setRecords(result.items);
      setMore(result.has_more);
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "读取历史失败。");
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [query, page, version]);

  function filter(event: FormEvent) {
    event.preventDefault();
    if (draft.from && draft.to && draft.from > draft.to) {
      setError("开始日期不能晚于结束日期。");
      return;
    }
    setError("");
    setPage(0);
    setQuery({ ...draft });
  }

  async function remove(id: string) {
    if (!window.confirm("删除这条学习记录？")) return;
    setDeleting(id);
    setError("");
    try {
      await deleteHistory(id);
      if (records.length === 1 && page > 0) setPage(page - 1);
      setVersion(current => current + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除失败。");
    } finally {
      setDeleting(null);
    }
  }

  async function updateFavorite(id: string) {
    if (!favoriteIds) return;
    setFavoriteBusy(id);
    setFavoriteError("");
    try {
      let saved = false;
      if (favoriteIds.has(id)) await removeFavorite(id);
      else saved = await confirmFavorite(id);
      setFavoriteIds(previous => {
        const next = new Set(previous);
        if (saved) next.add(id);
        else next.delete(id);
        return next;
      });
    } catch (cause) {
      setFavoriteError(cause instanceof Error ? cause.message : "无法更新收藏，请重试。");
    } finally {
      setFavoriteBusy(null);
    }
  }

  return (
    <>
      <section className="intro"><h1>学习历史</h1><p>查看已提交或跳过的练习。</p></section>
      <form className="panel history-filter" onSubmit={filter}>
        <label>学习目标或方向<input type="search" maxLength={160} value={draft.goal}
          onChange={event => setDraft({ ...draft, goal: event.target.value })} /></label>
        <label>开始日期<input type="date" value={draft.from}
          onChange={event => setDraft({ ...draft, from: event.target.value })} /></label>
        <label>结束日期<input type="date" value={draft.to}
          onChange={event => setDraft({ ...draft, to: event.target.value })} /></label>
        <button type="submit">筛选</button>
      </form>
      {error && <p className="error history-message" role="alert">{error}</p>}
      {favoriteError && <p className="error history-message" role="alert">{favoriteError}</p>}
      {loading ? <p className="history-message" role="status">正在加载…</p>
        : !records.length && !error ? <p className="history-message">没有符合条件的练习记录。</p>
        : records.map(attempt => (
          <article className="panel history-record" key={attempt.id}>
            <div className="history-meta">
              <span>{[attempt.goal, attempt.focus].filter(Boolean).join(" · ")}</span>
              <span>{dateTime.format(new Date(attempt.created_at))} · {attempt.question.kind === "card" && attempt.answer
                ? attempt.answer : attempt.question.code_id && attempt.state === "reviewed"
                ? attempt.review?.code_verdict || "模拟提交" : attempt.review?.confirmation_reason ? "参考答案未核实" : phase[attempt.state]}</span>
              <FavoriteStar saved={favoriteIds?.has(attempt.id) ?? false} busy={favoriteIds === null || favoriteBusy !== null}
                onClick={() => void updateFavorite(attempt.id)} />
            </div>
            <details>
              <summary>{attempt.question.title}</summary>
              <AttemptDetails attempt={attempt} />
            </details>
            <button className="secondary" onClick={() => void remove(attempt.id)} disabled={deleting !== null}>
              {deleting === attempt.id ? "正在删除" : "删除记录"}
            </button>
          </article>
        ))}
      {(page > 0 || more) && (
        <nav className="history-pages" aria-label="历史分页">
          <button className="secondary" disabled={page === 0 || loading} onClick={() => setPage(page - 1)}>上一页</button>
          <span>第 {page + 1} 页</span>
          <button className="secondary" disabled={!more || loading} onClick={() => setPage(page + 1)}>下一页</button>
        </nav>
      )}
    </>
  );
}
