import { useEffect, useState } from "react";
import { FavoriteStar } from "./FavoriteStar";
import { NoteSources } from "./NoteSources";
import { readFavorites, removeFavorite } from "./favoritesApi";
import type { Favorites } from "./favoritesApi";

export function FavoritesPage() {
  const [data, setData] = useState<Favorites | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let controller: AbortController | null = null;
    function refresh() {
      controller?.abort();
      const current = new AbortController();
      controller = current;
      void readFavorites(current.signal).then(setData).catch((cause: unknown) => {
        if (!current.signal.aborted) setError(cause instanceof Error ? cause.message : "读取收藏失败。");
      });
    }
    if (busy === null) {
      refresh();
      window.addEventListener("focus", refresh);
    }
    return () => {
      controller?.abort();
      window.removeEventListener("focus", refresh);
    };
  }, [busy]);

  async function remove(id: string) {
    setBusy(id);
    setError("");
    try {
      await removeFavorite(id);
      setData(previous => previous && { ...previous, items: previous.items.filter(item => item.attempt_id !== id) });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "无法取消收藏，请重试。");
    } finally {
      setBusy(null);
    }
  }

  return <>
    <section className="intro"><h1>{data?.folder ?? "收藏夹"}</h1></section>
    {error && <p className="error history-message" role="alert">{error}</p>}
    {!data && !error && <p role="status">正在加载…</p>}
    {data?.items.length === 0 && <p>还没有收藏的题目。</p>}
    {data?.items.map(item => (
      <article className="panel history-record" key={item.attempt_id}>
        <div className="history-meta">
          <span>{[item.goal, item.focus].filter(Boolean).join(" · ")}</span>
          <FavoriteStar saved busy={busy !== null} onClick={() => void remove(item.attempt_id)} />
        </div>
        <details>
          <summary>{item.question.title}</summary>
          <div className="attempt-details">
            <p>{item.question.prompt}</p>
            <h3>收藏时的参考内容</h3>
            {item.question.code_id ? <pre>{item.question.reference}</pre> : <p>{item.question.reference}</p>}
            <NoteSources sources={item.question.sources} evidence={item.question.source_evidence}
                         extension={item.question.reference_extension} />
          </div>
        </details>
      </article>
    ))}
  </>;
}
