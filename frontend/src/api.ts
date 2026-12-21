export interface Settings {
  goal: string;
  min_minutes: number;
  max_minutes: number;
  enabled: boolean;
  focus: string;
  hybrid_retrieval?: boolean;
  exercise_type?: string;
  code_topic?: string;
  daily_minutes?: number;
}

let browserAccount: string | null = null;

export function bindBrowserAccount(username: string | null) {
  browserAccount = username;
}

export async function settingsFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  if (browserAccount) headers.set("X-PopQuiz-Account", browserAccount);
  const result = await fetch(path, { ...init, headers });
  if (browserAccount && (result.status === 401 || result.headers.get("X-PopQuiz-Session") === "changed")) {
    window.location.reload();
    throw new Error("登录会话已变化，请重新打开设置。");
  }
  return result;
}

export interface SkillOption {
  id: string;
  label: string;
  needs_direction: boolean;
  uses_notes: boolean;
  instruction: string;
  presentation: "question" | "code" | "card";
}

export interface ScheduleStatus {
  settings: Settings;
  phase: "paused" | "needs_direction" | "needs_confirmation" | "preparing" | "waiting" | "answering" | "error";
  queued: number;
  seconds_until_due: number | null;
  error: string;
  answer_window_open: boolean;
  fixed_interval_seconds?: number | null;
  available_skills?: SkillOption[];
  code_topics?: [string, string][];
}

export interface RuntimeEnvironment {
  model: {
    name: string;
    status: "missing_key" | "untested" | "available" | "failed" | "unknown";
    detail: string;
  };
  docker: {
    status: "ready" | "missing_cli" | "engine_offline" | "missing_image" | "unknown";
    detail: string;
  } | null;
}

async function request(
  method: string, path = "", data?: Settings | { goal: string }, signal?: AbortSignal,
): Promise<Response> {
  const response = await settingsFetch(`/v1/settings${path}`, {
    method,
    headers: data ? { "Content-Type": "application/json" } : undefined,
    body: data ? JSON.stringify(data) : undefined,
    signal,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.message ?? body?.detail;
    const message = typeof detail === "string" ? detail : "本机服务未能完成操作，请检查后重试。";
    throw new Error(message);
  }
  return response;
}

export async function getSettings(): Promise<ScheduleStatus> {
  return (await request("GET")).json();
}

export async function getRuntimeEnvironment(checkDocker: boolean, signal: AbortSignal): Promise<RuntimeEnvironment> {
  const path = checkDocker ? "/environment?check_docker=true" : "/environment";
  return (await request("GET", path, undefined, signal)).json();
}

export async function getDesktopConnection(signal: AbortSignal): Promise<boolean> {
  return (await (await request("GET", "/device-status", undefined, signal)).json()).connected;
}

export async function saveSettings(settings: Settings): Promise<ScheduleStatus> {
  return (await request("PUT", "", settings)).json();
}

export interface DailyPlan {
  day: string;
  goal: string;
  focus: string;
  daily_minutes: number;
  target: number;
  submitted: number;
  remaining_review: { topic: string; difficulty: string; count: number }[];
  remaining_general: number;
}

export async function getDailyPlan(signal: AbortSignal): Promise<DailyPlan | null> {
  return (await request("GET", "/plan", undefined, signal)).json();
}

export async function stopBackground(): Promise<void> {
  await request("POST", "/exit");
}

export async function suggestDirections(goal: string, signal: AbortSignal): Promise<string[]> {
  const response = await request("POST", "/directions", { goal }, signal);
  return (await response.json()).directions;
}

export async function revealQuestion(): Promise<void> {
  await request("POST", "/show-question");
}
