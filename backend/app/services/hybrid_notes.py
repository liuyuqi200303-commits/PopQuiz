"""结合关键词排名和笔记向量的相似度。"""

from math import isfinite, sqrt
import re
import sqlite3
import unicodedata

from backend.app.db.notes import NoteStore
from backend.app.domain.notes import MAX_EXCERPTS, Embedder, EmbeddingUnavailable, NoteExcerpt

from .notes import note_body, rank_notes

MIN_SIMILARITY = 0.50
RANK_OFFSET = 60


def _unit(vector: list[float]) -> list[float]:
    norm = sqrt(sum(value * value for value in vector))
    if not norm or not isfinite(norm):
        raise EmbeddingUnavailable("无效的文本向量。")
    return [value / norm for value in vector]


def _exact_heading(query: str, heading: str) -> bool:
    term = unicodedata.normalize("NFKC", query).strip().casefold()
    title = unicodedata.normalize("NFKC", heading).casefold()
    if len(term) < 2:
        return False
    if term.isascii():
        return re.search(r"(?<![a-z0-9_])" + re.escape(term) + r"(?![a-z0-9_])", title) is not None
    return term in title


def search_hybrid_notes(store: NoteStore, embedder: Embedder, goal: str, focus: str) -> tuple[NoteExcerpt, ...]:
    excerpts = store.excerpts()
    keywords = rank_notes(excerpts, goal, focus)
    query = focus.strip() or goal.strip()
    documents = {excerpt.id: excerpt for excerpt in excerpts if note_body(excerpt)}
    if not query or not documents:
        return keywords

    headings = {key: excerpt.heading.rsplit(" › ", 1)[-1] for key, excerpt in documents.items()}
    try:
        cached = store.embeddings(embedder.cache_key)
        missing = [key for key in documents if key not in cached]
        texts = [f"{headings[key]}\n{note_body(documents[key])}" for key in missing]
        query_vector, *new_vectors = map(_unit, embedder.embed([query, *texts]))
        new = dict(zip(missing, new_vectors, strict=True))
        vectors = {**cached, **new}
        cosine = {key: sum(a * b for a, b in zip(query_vector, vectors[key], strict=True)) for key in documents}
        if new:
            store.save_embeddings(embedder.cache_key, new)
    except (EmbeddingUnavailable, sqlite3.Error, ValueError, TypeError, KeyError):
        return keywords

    semantic = sorted(
        (key for key, score in cosine.items() if score >= MIN_SIMILARITY), key=cosine.__getitem__, reverse=True,
    )[:MAX_EXCERPTS]
    keyword_rank = {excerpt.id: rank for rank, excerpt in enumerate(keywords, start=1)}
    vector_rank = {key: rank for rank, key in enumerate(semantic, start=1)}
    exact = {key for key in keyword_rank if _exact_heading(query, headings[key])}
    candidates = exact | set(semantic) | {key for key in keyword_rank if cosine[key] >= MIN_SIMILARITY}

    def priority(key: str) -> tuple[bool, float, float, str]:
        lexical = 1 / (RANK_OFFSET + keyword_rank[key]) if key in keyword_rank else 0
        vector = 1 / (RANK_OFFSET + vector_rank[key]) if key in vector_rank else 0
        return key in exact, lexical + vector, cosine[key], key

    ordered = sorted(candidates, key=priority, reverse=True)[:MAX_EXCERPTS]
    return tuple(documents[key] for key in ordered)
