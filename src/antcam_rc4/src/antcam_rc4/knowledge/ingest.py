"""Document ingestion: text, Markdown, reStructuredText and optional PDF."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from antcam_rc4.knowledge.models import Chunk
from antcam_rc4.knowledge.store import KnowledgeStore

_TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst"}
_PDF_SUFFIXES = {".pdf"}


@dataclass(frozen=True, slots=True)
class IngestResult:
    document_id: str
    source_id: str
    path: str
    chunks: int
    skipped: bool = False


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_text(
    text: str,
    *,
    max_chars: int = 1400,
    overlap_chars: int = 160,
) -> list[tuple[str, str]]:
    """Split text into section-aware chunks.

    Returns ``(heading, text)`` pairs. Paragraphs are kept whole when possible;
    very long paragraphs are split on word boundaries. Overlap keeps a small
    tail from the previous chunk for retrieval continuity.
    """
    text = clean_text(text)
    if not text:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[tuple[str, str]] = []
    heading = ""
    buffer = ""

    def flush(tail: str) -> str:
        nonlocal buffer
        if buffer:
            chunks.append((heading, buffer.strip()))
        return tail[-overlap_chars:] if overlap_chars > 0 and tail else ""

    for paragraph in paragraphs:
        if paragraph.startswith("#"):
            first_line = paragraph.splitlines()[0].lstrip("#").strip()
            if first_line:
                heading = first_line
        candidate = f"{buffer}\n\n{paragraph}".strip() if buffer else paragraph
        if len(candidate) <= max_chars:
            buffer = candidate
            continue

        tail = flush(buffer)
        if len(paragraph) <= max_chars:
            buffer = f"{tail}\n\n{paragraph}".strip() if tail else paragraph
            continue

        words = paragraph.split()
        current = tail
        for word in words:
            proposed = f"{current} {word}".strip()
            if len(proposed) > max_chars and current:
                chunks.append((heading, current.strip()))
                current = f"{current[-overlap_chars:]} {word}".strip() if overlap_chars else word
            else:
                current = proposed
        buffer = current

    if buffer.strip():
        chunks.append((heading, buffer.strip()))
    return chunks


def _read_pdf(path: Path) -> list[tuple[int, str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "PDF ingestion requires pypdf; install with: uv pip install 'antcam-rc4[knowledge]'"
        ) from exc

    reader = PdfReader(str(path))
    return [(index + 1, page.extract_text() or "") for index, page in enumerate(reader.pages)]


def _read_text(path: Path) -> list[tuple[int | None, str]]:
    return [(None, path.read_text(encoding="utf-8", errors="replace"))]


def ingest_path(
    store: KnowledgeStore,
    path: str | Path,
    *,
    source_id: str,
    title: str | None = None,
    language: str = "en",
    max_chars: int = 1400,
    overlap_chars: int = 160,
) -> IngestResult:
    """Ingest one file. Duplicate content (SHA-256) is skipped."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    suffix = path.suffix.lower()
    if suffix not in _TEXT_SUFFIXES | _PDF_SUFFIXES:
        raise ValueError(f"unsupported document type: {suffix or '(none)'}")

    data = path.read_bytes()
    digest = sha256_bytes(data)
    document_id = f"doc_{digest[:16]}"
    inserted = store.add_document(
        document_id=document_id,
        source_id=source_id,
        path=str(path),
        sha256=digest,
        format=suffix.lstrip("."),
        title=title or path.stem,
        language=language,
    )
    if not inserted:
        return IngestResult(document_id=document_id, source_id=source_id, path=str(path), chunks=0, skipped=True)

    pages = _read_pdf(path) if suffix in _PDF_SUFFIXES else _read_text(path)
    chunks: list[Chunk] = []
    ordinal = 0
    for page, page_text in pages:
        for heading, chunk in chunk_text(page_text, max_chars=max_chars, overlap_chars=overlap_chars):
            ordinal += 1
            chunks.append(
                Chunk(
                    id=None,
                    document_id=document_id,
                    ordinal=ordinal,
                    heading=heading,
                    page=page,
                    text=chunk,
                    token_count=len(chunk.split()),
                )
            )
    store.add_chunks(chunks)
    return IngestResult(document_id=document_id, source_id=source_id, path=str(path), chunks=len(chunks))


def ingest_directory(
    store: KnowledgeStore,
    root: str | Path,
    *,
    source_id: str,
    language: str = "en",
    max_chars: int = 1400,
    overlap_chars: int = 160,
) -> list[IngestResult]:
    root = Path(root)
    results: list[IngestResult] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES | _PDF_SUFFIXES:
            continue
        results.append(
            ingest_path(
                store,
                path,
                source_id=source_id,
                language=language,
                max_chars=max_chars,
                overlap_chars=overlap_chars,
            )
        )
    return results
