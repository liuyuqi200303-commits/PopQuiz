import { settingsFetch } from "./api";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";

const ENDPOINT = "/v1/settings/notes";
const MAX_TEXT_BYTES = 800_000;
const MAX_DOCUMENT_BYTES = 8 * 1024 * 1024;

async function sendNote(file: File): Promise<Response> {
  if (/\.(docx|pdf)$/i.test(file.name)) {
    if (file.size > MAX_DOCUMENT_BYTES) throw new Error("文档太大，请拆分为不超过 8 MB 的文件。");
    return settingsFetch(`${ENDPOINT}/documents?${new URLSearchParams({ name: file.name })}`, {
      method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
    });
  }
  if (!/\.(md|txt)$/i.test(file.name)) throw new Error("请选择 Markdown、TXT、Word（.docx）或有文本层的 PDF。");
  if (file.size > MAX_TEXT_BYTES) throw new Error("文件太大，请选用 20 万字符以内的笔记。");
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
  } catch {
    throw new Error("请先将笔记保存为 UTF-8 编码。");
  }
  return settingsFetch(ENDPOINT, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: file.name, text }),
  });
}

interface Note {
  id: string;
  name: string;
  chunks: number;
}

async function checkResponse(response: Response, fallback: string) {
  if (response.ok) return;
  if (response.status === 404 && response.url.endsWith(ENDPOINT)) {
    throw new Error("后台尚未加载笔记功能，请退出后台并重新打开 PopQuiz。");
  }
  const error = await response.json().catch(() => null);
  throw new Error(typeof error?.detail === "string" ? error.detail : fallback);
}

export function NotesPage() {
  const [notes, setNotes] = useState<Note[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    async function loadNotes() {
      try {
        const response = await settingsFetch(ENDPOINT, { signal: controller.signal });
        await checkResponse(response, "未能加载笔记，请重试。");
        const result: Note[] = await response.json();
        if (!controller.signal.aborted) setNotes(result);
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "未能加载笔记。");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void loadNotes();
    return () => controller.abort();
  }, []);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy) return;
    const form = event.currentTarget;
    setError("");
    setMessage("");
    setBusy(true);
    try {
      const response = await sendNote(file);
      await checkResponse(response, "未能导入笔记，请检查格式。");
      const note: Note = await response.json();
      setNotes(current => [note, ...current.filter(item => item.name !== note.name)]);
      setMessage(`「${note.name}」已导入。`);
      setFile(null);
      form.reset();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "未能导入笔记。");
    } finally {
      setBusy(false);
    }
  }

  async function remove(note: Note) {
    if (!window.confirm(`从笔记库移除「${note.name}」？`)) return;
    setError("");
    setMessage("");
    setBusy(true);
    try {
      const response = await settingsFetch(`${ENDPOINT}/${encodeURIComponent(note.id)}`, { method: "DELETE" });
      await checkResponse(response, "未能移除笔记，请重试。");
      setNotes(current => current.filter(item => item.id !== note.id));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "未能移除笔记。");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <section className="intro">
      <h1>本地笔记</h1>
      <p>导入后可以按学习方向检索文字片段，并将相关片段交给你配置的模型出题。扫描版 PDF 需先做 OCR。</p>
    </section>
    <form className="panel history-filter notes-upload" onSubmit={upload}>
      <label>选择 Markdown、TXT、Word 或 PDF
        <input type="file" accept=".md,.txt,.docx,.pdf" disabled={busy || loading} onChange={event => setFile(event.target.files?.[0] ?? null)} />
      </label>
      <button disabled={!file || busy || loading} type="submit">导入笔记</button>
    </form>
    {error && <p role="alert" className="error history-message">{error}</p>}
    {message && <p role="status" className="message history-message">{message}</p>}
    {loading ? <p role="status">正在加载…</p> : notes.length === 0 && !error && <p>还没有导入笔记。</p>}
    {notes.map(note => <article className="panel notes-record" key={note.id}>
      <div>
        <h2>{note.name}</h2>
        <p>{note.chunks} 个可检索片段</p>
      </div>
      <button type="button" className="secondary" disabled={busy} onClick={() => void remove(note)}>移除</button>
    </article>)}
  </>;
}
