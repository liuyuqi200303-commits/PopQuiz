import { settingsFetch } from "./api";
import { useEffect, useState } from "react";

interface DeckSummary { label: string; count: number }
interface NoteOption { id: string; name: string }
const ENDPOINT = "/v1/settings/flashcards";

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message = body?.message ?? body?.detail;
    throw new Error(response.status === 404
      ? "请重启 PopQuiz 后再打开知识卡生成。"
      : typeof message === "string" ? message : "知识卡请求失败，请重试。");
  }
  return response.json();
}

export function FlashcardBuilder({ disabled }: { disabled: boolean }) {
  const [source, setSource] = useState<"topic" | "note">("topic");
  const [topic, setTopic] = useState("");
  const [noteId, setNoteId] = useState("");
  const [vocabularyOnly, setVocabularyOnly] = useState(false);
  const [notes, setNotes] = useState<NoteOption[]>([]);
  const [deck, setDeck] = useState<DeckSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const abort = new AbortController();
    void Promise.all([
      settingsFetch(ENDPOINT, { signal: abort.signal }).then(read<DeckSummary>),
      settingsFetch("/v1/settings/notes", { signal: abort.signal }).then(read<NoteOption[]>),
    ]).then(([current, items]) => {
      setDeck(current);
      setNotes(items);
    }).catch((cause: unknown) => {
      if (!abort.signal.aborted) setError(cause instanceof Error ? cause.message : "无法读取知识卡设置。");
    });
    return () => abort.abort();
  }, []);

  async function generate() {
    setBusy(true);
    setError("");
    try {
      const response = await settingsFetch(ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...(source === "topic" ? { topic: topic.trim() } : { note_id: noteId }),
          vocabulary_only: vocabularyOnly,
        }),
      });
      setDeck(await read<DeckSummary>(response));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "生成失败，请重试。");
    } finally {
      setBusy(false);
    }
  }

  return <fieldset className="flashcard-builder" disabled={disabled || busy}>
    <legend>生成知识卡</legend>
    <label className="exercise-type">卡片来源
      <select value={source} onChange={event => setSource(event.target.value === "note" ? "note" : "topic")}>
        <option value="topic">输入主题</option>
        <option value="note">已导入的笔记</option>
      </select>
    </label>
    {source === "topic" ? <label className="exercise-type">卡片主题
      <input type="text" value={topic} maxLength={160} placeholder="例如，LangGraph 状态与检查点"
             onChange={event => setTopic(event.target.value)}
             onKeyDown={event => { if (event.key === "Enter") event.preventDefault(); }} />
    </label> : <label className="exercise-type">选择笔记
      <select value={noteId} onChange={event => setNoteId(event.target.value)}>
        <option value="">{notes.length ? "请选择一份笔记" : "先在「本地笔记」导入文件"}</option>
        {notes.map(note => <option key={note.id} value={note.id}>{note.name}</option>)}
      </select>
    </label>}
    <label className="flashcard-option">
      <input type="checkbox" checked={vocabularyOnly}
             onChange={event => setVocabularyOnly(event.target.checked)} />
      只生成单词卡
    </label>
    <p className="message">{source === "note" ? "最多发送 4 个笔记片段给已配置的模型。" : "发送主题给已配置的模型。"}成功后替换当前卡组。</p>
    <button type="button" disabled={source === "topic" ? !topic.trim() : !noteId}
            onClick={() => void generate()}>{busy ? "正在生成…" : "生成并保存"}</button>
    {deck && <p role="status" className="message">{deck.count ? `当前卡组 · ${deck.label}（${deck.count} 张）` : "当前使用内置知识卡。"}</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </fieldset>;
}
