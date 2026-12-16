import { settingsFetch } from "./api";
import type { Attempt } from "./historyApi";

const ROOT = "/v1/settings/favorites";

export interface Favorite {
  attempt_id: string;
  goal: string;
  focus: string;
  question: Attempt["question"];
}

export interface Favorites {
  folder: string;
  items: Favorite[];
}

export async function readFavorites(signal: AbortSignal): Promise<Favorites> {
  const response = await settingsFetch(ROOT, { signal });
  if (response.status === 404) {
    throw new Error("后台尚未加载收藏功能。请先完成或关闭当前答题弹窗，再到「练习设置」退出后台，重新打开 PopQuiz。");
  }
  if (response.status === 403) throw new Error("本机会话已失效，请刷新网页后再打开收藏夹。");
  if (!response.ok) throw new Error("未能加载收藏夹，请重试。");
  return response.json();
}

export async function confirmFavorite(attemptId: string): Promise<boolean> {
  const request = await settingsFetch(`${ROOT}/questions/${encodeURIComponent(attemptId)}`, { method: "POST" });
  if (!request.ok) throw new Error("无法打开收藏确认，请刷新后重试。");
  const pending: { request_id: string; title: string; folder: string } = await request.json();
  const approved = window.confirm(`将「${pending.title}」加入${pending.folder}？`);
  const response = await settingsFetch(`${ROOT}/requests/${encodeURIComponent(pending.request_id)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approved }),
  });
  if (!response.ok) throw new Error("无法更新收藏，请重试。");
  const result: { saved: boolean } = await response.json();
  return result.saved;
}

export async function removeFavorite(attemptId: string): Promise<void> {
  const response = await settingsFetch(`${ROOT}/questions/${encodeURIComponent(attemptId)}`, { method: "DELETE" });
  if (!response.ok) throw new Error("无法取消收藏，请重试。");
}
