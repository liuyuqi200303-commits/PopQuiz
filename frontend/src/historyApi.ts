import { settingsFetch } from "./api";
export interface Attempt {
  id: string;
  goal: string;
  focus: string;
  question: {
    title: string; prompt: string; reference: string; tags: string[]; difficulty: string; sources?: string[];
    code_id?: string | null; kind?: "question" | "card";
    source_evidence?: [string, string][]; reference_extension?: string;
  };
  answer: string;
  created_at: string;
  state: "pending" | "reviewed" | "failed" | "skipped";
  review: {
    correct_points: string[]; supplement_points: string[]; weak_topics?: string[];
    verified_reference?: string; confirmation_reason?: string; example_answer?: string;
    extension_points?: string[]; feedback_separated?: boolean;
    code_verdict?: string;
    objective_verdict?: "correct" | "incorrect" | "unrecognized" | null;
  } | null;
}

export interface HistoryFilters {
  goal: string;
  from: string;
  to: string;
}

export const PAGE_SIZE = 25;

function midnight(day: string, nextDay = false): string {
  const date = new Date(`${day}T00:00:00`);
  if (nextDay) date.setDate(date.getDate() + 1);
  return date.toISOString();
}

export async function readHistory(filters: HistoryFilters, page: number, signal: AbortSignal):
Promise<{ items: Attempt[]; has_more: boolean }> {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
  if (filters.goal.trim()) params.set("goal", filters.goal.trim());
  if (filters.from) params.set("from_at", midnight(filters.from));
  if (filters.to) params.set("before_at", midnight(filters.to, true));
  const response = await settingsFetch(`/v1/settings/history?${params}`, { signal });
  if (response.status === 404) throw new Error("请重启 PopQuiz 后再打开学习历史。");
  if (!response.ok) throw new Error("未能加载学习历史，请重试。");
  return response.json();
}

export async function deleteHistory(id: string): Promise<void> {
  const response = await settingsFetch(`/v1/settings/history/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!response.ok && response.status !== 404) throw new Error("未能删除这条记录，请重试。");
}
