import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { App } from "./App";
import { bindBrowserAccount, settingsFetch } from "./api";

type Session = { username: string | null };

async function accountRequest(path: string, method = "GET", data?: object): Promise<Response> {
  const send = path === "logout" || path === "model-key" ? settingsFetch : fetch;
  const response = await send(`/v1/auth/${path}`, {
    method, headers: data ? { "Content-Type": "application/json" } : undefined,
    body: data ? JSON.stringify(data) : undefined,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : "无法完成账号操作，请检查填写内容后重试。");
  }
  return response;
}

export function AccountApp() {
  const [session, setSession] = useState<Session | "local" | null>(null);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    void fetch("/v1/auth/session").then(async response => {
      if (response.status === 404) return "local" as const;
      if (!response.ok) throw new Error("无法读取账号会话。");
      return await response.json() as Session;
    }).then(result => {
      if (!active) return;
      bindBrowserAccount(result === "local" ? null : result.username);
      setSession(result);
    })
      .catch(() => { if (active) setError("无法连接 PopQuiz，请刷新页面重试。"); });
    return () => { active = false; };
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await accountRequest(mode, "POST", { username: username.trim(), password });
      const next = await response.json() as Session;
      bindBrowserAccount(next.username);
      setSession(next);
      setPassword("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "登录失败。");
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    try {
      await accountRequest("logout", "POST");
      bindBrowserAccount(null);
      setSession({ username: null });
    } catch (cause) {
      window.alert(cause instanceof Error ? cause.message : "退出登录失败。");
    }
  }

  if (session === "local") return <App modelKey={<AccountModelKey local />} />;
  if (session?.username) return <App key={session.username}
    account={{ username: session.username, logout }} modelKey={<AccountModelKey />} />;
  if (!session) return <main className="shell intro" role="status">{error || "正在连接 PopQuiz…"}</main>;
  return <main className="shell account-shell">
    <section className="panel">
      <h1>{mode === "login" ? "登录 PopQuiz" : "注册 PopQuiz"}</h1>
      <form className="account-form" onSubmit={submit}>
        <label>用户名
          <input value={username} onChange={event => setUsername(event.target.value)} required
                 autoComplete="username" pattern="[a-zA-Z0-9_]{3,32}" title="3–32 个字母、数字或下划线" />
        </label>
        <label>密码
          <input type="password" value={password} onChange={event => setPassword(event.target.value)} required
                 autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={8} maxLength={128} />
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="form-footer">
          <button disabled={busy}>{mode === "login" ? "登录" : "注册并登录"}</button>
          <button type="button" className="secondary" disabled={busy} onClick={() => {
            setMode(mode === "login" ? "register" : "login"); setError("");
          }}>{mode === "login" ? "创建账号" : "返回登录"}</button>
        </div>
      </form>
    </section>
  </main>;
}

function AccountModelKey({ local = false }: { local?: boolean }) {
  const [key, setKey] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function update(apiKey: string) {
    setBusy(true);
    try {
      if (local) {
        const response = await settingsFetch("/v1/settings/model-key", {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: apiKey }),
        });
        if (!response.ok) {
          const body = await response.json().catch(() => null);
          throw new Error(body?.message || body?.detail || "无法更新密钥，请重启 PopQuiz 后重试。");
        }
      } else {
        await accountRequest("model-key", "PUT", { api_key: apiKey });
      }
      setKey("");
      setMessage(apiKey ? "模型密钥已设置。" : "模型密钥已清除。");
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "保存失败。");
    } finally {
      setBusy(false);
    }
  }

  return <details className="runtime">
    <summary>个人模型密钥</summary>
    <p className="runtime-detail">{local
      ? "密钥由 Windows 当前用户加密，保存在应用的 .data 目录。清除后本次停用，重启时可读取环境变量。"
      : "使用自己的百炼额度。密钥暂存在服务端内存，服务重启后需重新填写。"}</p>
    <div className="account-form">
      <label>百炼 API Key<input type="password" autoComplete="off" disabled={busy} maxLength={512} value={key}
        onChange={event => setKey(event.target.value)} onKeyDown={event => { if (event.key === "Enter") event.preventDefault(); }} /></label>
      <div className="status-actions">
        <button type="button" disabled={busy || !key.trim()} onClick={() => void update(key.trim())}>设置密钥</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => void update("")}>清除密钥</button>
      </div>
      {message && <p className="runtime-detail" role="status">{message}</p>}
    </div>
  </details>;
}
