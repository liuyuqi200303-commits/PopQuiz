"""切分本地资料并按学习方向检索关键词。"""

from pathlib import PurePath
import re
import unicodedata

from backend.app.db.notes import NoteStore
from backend.app.domain.notes import MAX_EXCERPTS, MAX_NOTE_LENGTH, NoteChunk, NoteExcerpt, NoteSummary

CHUNK_SIZE = 600
_HEADING = re.compile(r"^[ \t]{0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_WORDS = re.compile(r"[a-z][a-z0-9_+#-]*|[\u3400-\u9fff]+")
_GENERIC = re.compile(r"知识点|练习|学习|入门|基础|概念辨析|基本概念|相关内容|以及|[的与和及]")
_STOP_WORDS = {"the", "a", "an", "and", "or", "to", "of", "for", "in", "intro", "basics"}
_ATTRIBUTION = re.compile(
    r"^[\s>*_-]*(?:资料来源|来源说明|来源|原文链接|参考资料|参考链接|出处|sources?|references?)"
    r"[\s*_]*[:：]",
    re.IGNORECASE,
)


def split_note(name: str, text: str, *, heading: str = "", page: int | None = None) -> list[NoteChunk]:
    chunks: list[NoteChunk] = []
    headings: list[tuple[int, str]] = []
    buffer: list[str] = []
    first, last, size = 0, 0, 0
    fence = ""
    markdown = PurePath(name).suffix.lower() == ".md"

    def flush() -> None:
        nonlocal size
        if buffer:
            title = " › ".join(label for _, label in headings) or heading
            chunks.append(NoteChunk(title, first, last, "\n".join(buffer), page))
            buffer.clear()
            size = 0

    for line_number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        marker = _FENCE.match(line) if markdown else None
        heading_match = _HEADING.match(line) if markdown and not fence and not marker else None
        if heading_match:
            flush()
            level = len(heading_match[1])
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, heading_match[2][:120]))
            continue
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token.startswith(fence) and not line[marker.end():].strip():
                fence = ""
        if not line.strip() and not fence:
            flush()
            continue
        for start in range(0, max(1, len(line)), CHUNK_SIZE):
            piece = line[start:start + CHUNK_SIZE]
            if buffer and size + len(piece) + 1 > CHUNK_SIZE:
                flush()
            if not buffer:
                first = line_number
            last = line_number
            buffer.append(piece)
            size += len(piece) + 1
    flush()
    return [chunk for chunk in chunks if chunk.text.strip()]


def import_note(store: NoteStore, name: str, text: str) -> tuple[NoteSummary, bool]:
    name = name.strip()
    if re.search(r"[/\\\x00-\x1f]", name) or PurePath(name).suffix.lower() not in {".md", ".txt"}:
        raise ValueError("请选择 Markdown（.md）或文本（.txt）笔记。")
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip() or len(text) > MAX_NOTE_LENGTH or "\0" in text:
        raise ValueError("笔记必须是非空文本，且不超过 20 万字符。")
    chunks = split_note(name, text)
    if not chunks:
        raise ValueError("没有找到可以检索的笔记正文。")
    return store.add(name, text, chunks)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _keywords(text: str) -> set[str]:
    words: set[str] = set()
    for word in _WORDS.findall(_normalize(text)):
        if word.isascii():
            word = word.strip(".-")
            if len(word) >= 2 and word not in _STOP_WORDS:
                words.add(word)
            continue
        for term in _GENERIC.split(word):
            if 2 <= len(term) <= 8:
                words.add(term)
            if len(term) > 3:
                words.update(term[index:index + 3] for index in range(len(term) - 2))
    return words


def _matching_terms(text: str, keywords: set[str]) -> set[str]:
    normalized = _normalize(text)
    words = set(_WORDS.findall(normalized))
    return {
        keyword for keyword in keywords
        if (keyword in words if keyword.isascii() else keyword in normalized)
    }


def _short_terms(terms: set[str]) -> set[str]:
    return {
        term[index:index + 2]
        for term in terms if not term.isascii() and len(term) >= 3
        for index in range(len(term) - 1)
    } - terms


def note_body(excerpt: NoteExcerpt) -> str:
    return "\n".join(line for line in excerpt.text.splitlines() if not _ATTRIBUTION.match(line)).strip()


def search_notes(store: NoteStore, goal: str, focus: str) -> tuple[NoteExcerpt, ...]:
    return rank_notes(store.excerpts(), goal, focus)


def rank_notes(excerpts: tuple[NoteExcerpt, ...], goal: str, focus: str) -> tuple[NoteExcerpt, ...]:
    goal_terms = _keywords(goal)
    required = _keywords(focus) or goal_terms
    if not required:
        return ()

    short_terms = _short_terms(required)
    keywords = required | goal_terms | short_terms
    ranked = []
    for excerpt in excerpts:
        body = note_body(excerpt)
        if not body:
            continue
        section = excerpt.heading.rsplit(" › ", 1)[-1]
        body_hits = _matching_terms(body, keywords)
        section_hits = _matching_terms(section, keywords)
        matches = required & (body_hits | section_hits)
        short_hits = short_terms & (body_hits | section_hits)
        filename_hits = _matching_terms(PurePath(excerpt.name).stem, keywords)
        if not matches and not short_hits:
            # Without a section heading, a matching filename can still identify a short note.
            if excerpt.heading or not (required & filename_hits):
                continue
        evidence_score = 3 * sum(map(len, required & body_hits)) + 2 * sum(map(len, required & section_hits))
        evidence_score += len(short_hits)
        context_score = sum(len(word) for word in (goal_terms - matches) & (body_hits | section_hits | filename_hits))
        ranked.append(((evidence_score, context_score), excerpt))
    ranked.sort(key=lambda result: result[0], reverse=True)
    selected: list[NoteExcerpt] = []
    repeated: list[NoteExcerpt] = []
    sections: set[tuple[str, str, int | None]] = set()
    for _, excerpt in ranked:
        section_key = (excerpt.name, excerpt.heading, excerpt.page)
        if section_key in sections:
            repeated.append(excerpt)
        else:
            sections.add(section_key)
            selected.append(excerpt)
            if len(selected) == MAX_EXCERPTS:
                return tuple(selected)
    return tuple((selected + repeated)[:MAX_EXCERPTS])
