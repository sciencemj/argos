"""Document parsing for the knowledge engine: a file in, its text in sections out, each
with the page (PDF page, slide) and heading it came from, then cut into chunks.

Docling is used when it is installed (better tables, formulas, scans); otherwise, or when
it fails on a file, built-in extractors take over: pypdf for PDF, the Office Open XML
parts read with the standard library for DOCX/PPTX/XLSX, and plain text for Markdown/TXT.
Parsers are synchronous (CPU-bound): the indexer runs them in a worker thread."""

import importlib.util
import logging
import re
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from xml.etree import ElementTree

log = logging.getLogger(__name__)

SUFFIXES = frozenset({".pdf", ".docx", ".pptx", ".xlsx", ".md", ".markdown", ".txt"})
# Python's expat (2.6+) refuses entity expansion bombs, so Office XML is parsed as is.
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_SHEET_ROWS = 5000
# Zip bombs: caps on the bytes actually inflated (not the sizes the archive claims).
MAX_PART_BYTES = 64 << 20
MAX_TOTAL_BYTES = 256 << 20


class ParseError(Exception):
    """The file cannot be read as its type (broken, encrypted, empty)."""


@dataclass
class Section:
    text: str
    page: int | None = None
    heading: str | None = None


@dataclass
class Parsed:
    parser: str  # docling | pypdf | ooxml | text | fake
    sections: list[Section] = field(default_factory=list[Section])
    title: str | None = None
    page_count: int | None = None


class Parser(Protocol):
    def parse(self, path: Path) -> Parsed: ...


# Built-in extractors ------------------------------------------------------------------------


def _pdf(path: Path) -> Parsed:
    from pypdf import PdfReader

    try:
        reader = PdfReader(path)
        pages = [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
        title = reader.metadata.title if reader.metadata else None
    except Exception as exc:  # pypdf raises many kinds for broken or encrypted files
        raise ParseError(f"PDF: {exc}") from exc
    sections = [Section(text, page=n) for n, text in pages if text.strip()]
    return Parsed("pypdf", sections, title or None, len(pages))


class _Archive:
    """An Office zip read with expanded-size caps, per part and for the whole file."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self._zip = archive
        self._left = MAX_TOTAL_BYTES

    def namelist(self) -> list[str]:
        return self._zip.namelist()

    def read(self, name: str) -> bytes:
        limit = min(MAX_PART_BYTES, self._left)
        try:
            with self._zip.open(name) as handle:
                data = handle.read(limit + 1)
        except KeyError as exc:
            raise ParseError(f"missing part {name}") from exc
        if len(data) > limit:
            raise ParseError(f"part {name} expands beyond the size limit")
        self._left -= len(data)
        return data


def _xml(archive: _Archive, name: str) -> ElementTree.Element:
    return ElementTree.fromstring(archive.read(name))


def _docx(archive: _Archive) -> Parsed:
    body = _xml(archive, "word/document.xml")
    sections: list[Section] = []
    heading: str | None = None
    lines: list[str] = []

    def flush() -> None:
        if lines:
            sections.append(Section("\n".join(lines), heading=heading))
            lines.clear()

    for paragraph in body.iter(f"{_W}p"):
        text = "".join(t.text or "" for t in paragraph.iter(f"{_W}t")).strip()
        style = paragraph.find(f"{_W}pPr/{_W}pStyle")
        name = (style.get(f"{_W}val") or "") if style is not None else ""
        if text and (name.startswith("Heading") or name == "Title"):
            flush()
            heading = text
        elif text:
            lines.append(text)
    flush()
    return Parsed("ooxml", sections)


def _number(name: str) -> int:
    match = re.search(r"(\d+)\.xml$", name)
    return int(match.group(1)) if match else 0


def _pptx(archive: _Archive) -> Parsed:
    slides = sorted(
        (n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
        key=_number,
    )
    sections: list[Section] = []
    for number, name in enumerate(slides, start=1):
        paragraphs = [
            "".join(t.text or "" for t in p.iter(f"{_A}t")).strip()
            for p in _xml(archive, name).iter(f"{_A}p")
        ]
        paragraphs = [p for p in paragraphs if p]
        if paragraphs:  # the first text on a slide is (almost always) its title
            sections.append(Section("\n".join(paragraphs), page=number, heading=paragraphs[0]))
    return Parsed("ooxml", sections, page_count=len(slides))


def _sheet_paths(archive: _Archive) -> list[tuple[str, str]]:
    """(sheet name, part path) in workbook order, through the workbook's relationships."""
    book = _xml(archive, "xl/workbook.xml")
    rels = _xml(archive, "xl/_rels/workbook.xml.rels")
    targets = {r.get("Id"): r.get("Target") or "" for r in rels.iter(f"{_PKG_REL}Relationship")}
    out: list[tuple[str, str]] = []
    for sheet in book.iter(f"{_S}sheet"):
        target = targets.get(sheet.get(f"{_R}id"), "")
        if target:
            part = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
            out.append((sheet.get("name") or part, str(PurePosixPath(part))))
    return out


def _xlsx(archive: _Archive) -> Parsed:
    shared: list[str] = []
    if "xl/sharedStrings.xml" in archive.namelist():
        shared = [
            "".join(t.text or "" for t in item.iter(f"{_S}t"))
            for item in _xml(archive, "xl/sharedStrings.xml").iter(f"{_S}si")
        ]
    sections: list[Section] = []
    for name, part in _sheet_paths(archive):
        rows: list[str] = []
        for row in _xml(archive, part).iter(f"{_S}row"):
            cells: list[str] = []
            for cell in row.iter(f"{_S}c"):
                kind, value = cell.get("t"), cell.find(f"{_S}v")
                if kind == "s" and value is not None and (value.text or "").isdigit():
                    index = int(value.text or 0)
                    cells.append(shared[index] if index < len(shared) else "")
                elif kind == "inlineStr":
                    cells.append("".join(t.text or "" for t in cell.iter(f"{_S}t")))
                elif value is not None:
                    cells.append(value.text or "")
            if any(c.strip() for c in cells):
                rows.append("\t".join(cells))
            if len(rows) >= MAX_SHEET_ROWS:  # shortcut: huge sheets are cut, not streamed
                break
        if rows:
            sections.append(Section("\n".join(rows), heading=name))
    return Parsed("ooxml", sections)


_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def _markdown(text: str) -> Parsed:
    if text.startswith("---\n"):  # YAML front matter (Obsidian properties)
        end = text.find("\n---", 4)
        if end != -1:
            text = text[end + 4 :]
    sections: list[Section] = []
    heading: str | None = None
    title: str | None = None
    lines: list[str] = []
    fence = False

    def flush() -> None:
        if "".join(lines).strip():
            sections.append(Section("\n".join(lines).strip(), heading=heading))
        lines.clear()

    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        match = None if fence else _HEADING.match(line)
        if match:
            flush()
            heading = match.group(2)
            if title is None and len(match.group(1)) == 1:
                title = heading
        else:
            lines.append(line)
    flush()
    return Parsed("text", sections, title)


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp949"):  # cp949: older Korean Windows text files
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def builtin_parse(path: Path) -> Parsed:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _pdf(path)
    if suffix in (".docx", ".pptx", ".xlsx"):
        try:
            with zipfile.ZipFile(path) as archive:
                return {".docx": _docx, ".pptx": _pptx, ".xlsx": _xlsx}[suffix](_Archive(archive))
        except (zipfile.BadZipFile, ElementTree.ParseError) as exc:
            raise ParseError(f"{suffix[1:].upper()}: {exc}") from exc
    if suffix in (".md", ".markdown"):
        return _markdown(_read_text(path))
    if suffix == ".txt":
        text = _read_text(path)
        return Parsed("text", [Section(text)] if text.strip() else [])
    raise ParseError(f"unsupported file type {suffix}")


# Docling -------------------------------------------------------------------------------------


def docling_available() -> bool:
    return importlib.util.find_spec("docling") is not None


class DoclingParser:
    """Docling's DocumentConverter. Its items carry a provenance (page number) and section
    headers start sections. shortcut: written against Docling's documented
    DoclingDocument.iterate_items / export_to_markdown and read defensively; any failure
    falls back to the built-in extractors (DefaultParser), so a Docling API change costs
    quality, never a document."""

    def __init__(self) -> None:
        from docling.document_converter import (  # pyright: ignore
            DocumentConverter,  # pyright: ignore
        )

        self._converter: Any = DocumentConverter()

    def parse(self, path: Path) -> Parsed:
        document: Any = self._converter.convert(str(path)).document
        sections: list[Section] = []
        heading: str | None = None
        for item, _level in document.iterate_items():
            text = str(getattr(item, "text", "") or "").strip()
            if not text:
                continue
            label = str(getattr(item, "label", "")).lower()
            prov: list[Any] = list(getattr(item, "prov", None) or [])
            page: int | None = getattr(prov[0], "page_no", None) if prov else None
            if "section_header" in label or label.endswith("title"):
                heading = text
                continue
            sections.append(Section(text, page=page, heading=heading))
        if not sections:  # nothing itemised: take the Markdown export
            parsed = _markdown(str(document.export_to_markdown()))
            parsed.parser = "docling"
            return parsed
        pages = getattr(document, "pages", None)
        return Parsed("docling", sections, page_count=len(pages) if pages else None)


class DefaultParser:
    """Docling first for the formats it handles better, the built-in extractors otherwise
    and whenever Docling fails."""

    def __init__(self, use_docling: bool | None = None) -> None:
        self._docling: Parser | None = None
        if use_docling if use_docling is not None else docling_available():
            try:
                self._docling = DoclingParser()
            except Exception as exc:
                log.warning("Docling unavailable, using built-in parsers: %s", exc)

    @property
    def docling(self) -> bool:
        return self._docling is not None

    def parse(self, path: Path) -> Parsed:
        if self._docling is not None and path.suffix.lower() in (
            ".pdf",
            ".docx",
            ".pptx",
            ".xlsx",
        ):
            try:
                parsed = self._docling.parse(path)
                if parsed.sections:
                    return parsed
            except Exception as exc:
                log.warning("Docling failed on %s, falling back: %s", path.name, exc)
        return builtin_parse(path)


# Chunking ------------------------------------------------------------------------------------


@dataclass
class Chunk:
    content: str
    page: int | None
    section: str | None
    token_count: int


def _pieces(text: str, size: int) -> Iterator[str]:
    """Paragraphs, with any longer than `size` cut at line or word ends."""
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        while len(paragraph) > size:
            cut = max(paragraph.rfind("\n", 0, size), paragraph.rfind(" ", 0, size))
            cut = cut if cut > size // 2 else size
            yield paragraph[:cut].strip()
            paragraph = paragraph[cut:].strip()
        if paragraph:
            yield paragraph


def tokens(text: str) -> int:
    """Rough token count (no tokenizer): words, with Hangul syllables counted apart."""
    hangul = len(re.findall(r"[가-힣]", text))
    return max(1, len(text.split()) + hangul // 2)


def chunk(sections: Iterable[Section], size: int = 900, overlap: int = 150) -> list[Chunk]:
    """Chunks of about `size` characters that never cross a page or section, each
    starting with the last `overlap` characters of the previous one in that section."""
    out: list[Chunk] = []
    for section in sections:
        current = ""
        for piece in _pieces(section.text, size):
            if current and len(current) + len(piece) + 2 > size:
                out.append(Chunk(current, section.page, section.heading, tokens(current)))
                tail = current[-overlap:]
                space = tail.find(" ")
                current = tail[space + 1 :] if 0 <= space < overlap // 2 else tail
            current = f"{current}\n\n{piece}" if current else piece
        if current.strip():
            out.append(Chunk(current.strip(), section.page, section.heading, tokens(current)))
    return out
