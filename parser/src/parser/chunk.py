"""Smart page-aware chunking for LLM extraction."""

from __future__ import annotations

from typing import Any


def _split_oversized_text(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split a single page's text cleanly if it exceeds max_chars."""
    if len(text) <= max_chars:
        return [text]
    step = max(1, max_chars - overlap)
    parts: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        slice_text = text[start:end].strip()
        if slice_text:
            parts.append(slice_text)
        if end >= len(text):
            break
        start += step
    return parts


def chunk_pages(
    pages: list[dict[str, Any]],
    max_chars: int = 8000,
    overlap: int = 500,
    min_chunk_chars: int = 500,
) -> list[dict[str, Any]]:
    """
    Combine cleaned pages into overlapping chunks bounded by max_chars.

    Each chunk tracks the page numbers it covers for traceability.
    Skips tiny trailing chunks (< min_chunk_chars) only when larger chunks already exist.
    """
    chunks: list[dict[str, Any]] = []
    current_chunk = ""
    current_pages: list[int] = []

    def _flush() -> None:
        nonlocal current_chunk, current_pages
        text = current_chunk.strip()
        if text:
            chunks.append(
                {
                    "text": text,
                    "pages": list(dict.fromkeys(current_pages)),
                    "char_count": len(text),
                }
            )
        current_chunk = ""
        current_pages = []

    for page in pages:
        raw_text = str(page.get("cleaned_text") or "").strip()
        if not raw_text:
            continue
        page_num = int(page["page"])

        for segment in _split_oversized_text(raw_text, max_chars=max_chars, overlap=overlap):
            sep = "\n\n" if current_chunk else ""
            if current_chunk and len(current_chunk) + len(sep) + len(segment) > max_chars:
                prev_text = current_chunk
                prev_last_page = current_pages[-1] if current_pages else page_num
                _flush()
                if overlap > 0:
                    overlap_text = prev_text[-overlap:].strip()
                    current_chunk = f"{overlap_text}\n\n{segment}" if overlap_text else segment
                    current_pages = [prev_last_page, page_num]
                else:
                    current_chunk = segment
                    current_pages = [page_num]
            else:
                current_chunk = f"{current_chunk}{sep}{segment}"
                current_pages.append(page_num)

    _flush()

    if len(chunks) > 1 and min_chunk_chars > 0:
        filtered = [c for c in chunks if c["char_count"] >= min_chunk_chars]
        if filtered:
            return filtered

    return chunks
