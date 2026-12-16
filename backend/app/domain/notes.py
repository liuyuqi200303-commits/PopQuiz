"""本地学习资料和带出处的片段。"""

from dataclasses import dataclass
from typing import Protocol, TypedDict

MAX_NOTE_LENGTH = 200_000
MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
MAX_EXCERPTS = 4
MAX_QUOTES_PER_SOURCE = 3
EvidenceIssues = dict[int, tuple[str, ...]]
_NOTE_ANSWER_FIELDS = frozenset({"reference", "source_ids", "source_evidence", "reference_extension"})


def note_repair_fields(assessment_mode: str) -> frozenset[str]:
    return _NOTE_ANSWER_FIELDS | {"rubric"} if assessment_mode == "open" else _NOTE_ANSWER_FIELDS


class SourceMaterial(TypedDict):
    citation: str
    text: str


class EmbeddingUnavailable(Exception):
    """当前不可用，检索可继续走关键词。"""


class Embedder(Protocol):
    @property
    def cache_key(self) -> str: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class NoteSummary:
    id: str
    name: str
    chunks: int


@dataclass(frozen=True)
class NoteChunk:
    heading: str
    first_line: int
    last_line: int
    text: str
    page: int | None = None


@dataclass(frozen=True)
class NoteExcerpt:
    id: str
    name: str
    heading: str
    first_line: int
    last_line: int
    text: str
    page: int | None = None

    @property
    def citation(self) -> str:
        location = f"{self.name} › {self.heading}" if self.heading else self.name
        if self.page is not None:
            return f"{location}（第 {self.page} 页）"
        if self.name.lower().endswith(".docx"):
            return location
        lines = str(self.first_line) if self.first_line == self.last_line else f"{self.first_line}–{self.last_line}"
        return f"{location}（第 {lines} 行）"
