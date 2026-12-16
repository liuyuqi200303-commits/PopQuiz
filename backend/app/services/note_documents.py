"""将 Word 正文和 PDF 文本层转换为既有笔记片段。"""

from collections.abc import Iterator
from dataclasses import asdict
from io import BytesIO
import json
from pathlib import PurePath
import re
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from backend.app.db.notes import NoteStore
from backend.app.domain.notes import MAX_DOCUMENT_BYTES, MAX_NOTE_LENGTH, NoteSummary
from .notes import split_note

_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MAX_PDF_PAGES = 150
_MAX_PAGE_CONTENT = 4 * 1024 * 1024
_HEADING_STYLE = re.compile(r"(?:heading|标题)\s*([1-9])", re.IGNORECASE)
_OUTLINE_LEVELS = tuple(str(level) for level in range(9))


class DocumentError(ValueError):
    """适合在导入界面展示的文档错误。"""


def _word_xml(document: ZipFile, path: str) -> ElementTree.Element:
    entry = document.getinfo(path)
    if entry.file_size > MAX_DOCUMENT_BYTES:
        raise DocumentError("Word 正文或样式过大，请拆分后上传。")
    xml = document.read(entry)
    if b"<!DOCTYPE" in xml or b"\0" in xml:
        raise DocumentError("Word 文件包含不支持的 XML 格式。")
    return ElementTree.fromstring(xml)


def _heading_level(style: str, properties: ElementTree.Element) -> int | None:
    outline = properties.find(f"{_WORD}pPr/{_WORD}outlineLvl")
    value = outline.get(f"{_WORD}val", "") if outline is not None else ""
    if value in _OUTLINE_LEVELS:
        return int(value) + 1
    match = _HEADING_STYLE.fullmatch(style)
    return int(match[1]) if match else None


def _word_sections(content: bytes) -> Iterator[tuple[str, str, int | None]]:
    if not content.startswith(b"PK\x03\x04"):
        raise DocumentError("无法读取 Word 文件，请选择有效的 .docx。")
    try:
        style_levels = {}
        with ZipFile(BytesIO(content)) as document:
            body = _word_xml(document, "word/document.xml").find(f"{_WORD}body")
            if "word/styles.xml" in document.namelist():
                styles = _word_xml(document, "word/styles.xml")
                for style in styles.findall(f"{_WORD}style"):
                    label = style.find(f"{_WORD}name")
                    style_id = style.get(f"{_WORD}styleId", "")
                    name = label.get(f"{_WORD}val", style_id) if label is not None else style_id
                    if style_id and (level := _heading_level(name, style)) is not None:
                        style_levels[style_id] = level
    except (BadZipFile, KeyError, RuntimeError, ElementTree.ParseError, CompressionError) as exc:
        raise DocumentError("无法读取 Word 文件，请选择有效的 .docx。") from exc
    if body is None:
        raise DocumentError("Word 文件没有可读取的正文。")

    headings: list[tuple[int, str]] = []
    paragraphs: list[str] = []
    for paragraph in body.iter(f"{_WORD}p"):
        parts = []
        for item in paragraph.iter():
            if item.tag == f"{_WORD}t":
                parts.append(item.text or "")
            elif item.tag in (f"{_WORD}tab", f"{_WORD}br", f"{_WORD}cr"):
                parts.append(" " if item.tag == f"{_WORD}tab" else "\n")
        text = "".join(parts).strip()
        if not text:
            continue
        style = paragraph.find(f"{_WORD}pPr/{_WORD}pStyle")
        style_name = style.get(f"{_WORD}val", "") if style is not None else ""
        level = _heading_level(style_name, paragraph) or style_levels.get(style_name)
        if level is not None:
            if paragraphs:
                yield " › ".join(title for _, title in headings), "\n\n".join(paragraphs), None
                paragraphs.clear()
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, " ".join(text.split())[:120]))
        else:
            paragraphs.append(text)
    if paragraphs:
        yield " › ".join(title for _, title in headings), "\n\n".join(paragraphs), None


def _pdf_sections(content: bytes) -> Iterator[tuple[str, str, int | None]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentError("缺少 PDF 解析依赖。安装 backend/requirements.txt 后重启 PopQuiz。") from exc
    if b"%PDF-" not in content[:1024]:
        raise DocumentError("无法读取 PDF，请选择有效的 .pdf 文件。")
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise DocumentError("PDF 已加密，请先解除密码保护。")
        if len(reader.pages) > _MAX_PDF_PAGES:
            raise DocumentError(f"PDF 最多支持 {_MAX_PDF_PAGES} 页，请拆分后上传。")
        for number, page in enumerate(reader.pages, start=1):
            stream = page.get_contents()
            if stream is not None and len(stream.get_data()) > _MAX_PAGE_CONTENT:
                raise DocumentError(f"PDF 第 {number} 页内容过大，请拆分或压缩后上传。")
            body = page.extract_text().strip()
            if body:
                yield "", body, number
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError("无法提取 PDF 文字，请确认文件完好且含有文本层。") from exc


def import_document(store: NoteStore, name: str, content: bytes) -> tuple[NoteSummary, bool]:
    name = name.strip()
    suffix = PurePath(name).suffix.lower()
    if len(name) > 160 or re.search(r"[/\\\x00-\x1f]", name) or suffix not in {".docx", ".pdf"}:
        raise DocumentError("请选择 Word（.docx）或 PDF（.pdf）文件。")
    if not content or len(content) > MAX_DOCUMENT_BYTES:
        raise DocumentError("文档必须非空，且不超过 8 MB。")
    chunks = []
    length = 0
    sections = _word_sections(content) if suffix == ".docx" else _pdf_sections(content)
    for heading, text, page in sections:
        text = text.replace("\0", "").strip()
        length += len(text)
        if length > MAX_NOTE_LENGTH:
            raise DocumentError("文档正文超过 20 万字符，请拆分后上传。")
        chunks.extend(split_note(name, text, heading=heading, page=page))
    if not chunks:
        if suffix == ".pdf":
            raise DocumentError("PDF 中没有可提取的文字。扫描件请先做 OCR，再上传带文本层的 PDF。")
        raise DocumentError("Word 文件没有可提取的正文。")
    identity = json.dumps([asdict(chunk) for chunk in chunks], ensure_ascii=False, separators=(",", ":"))
    return store.add(name, identity, chunks)
