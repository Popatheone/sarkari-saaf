"""Aggressive regex text cleanup to minimize LLM tokens while preserving line structure."""

from __future__ import annotations

import re
from typing import Any

# Keep basic ASCII (Latin, digits, punctuation) + Devanagari (Hindi) + common symbols
_NON_ENG_HIN_RE = re.compile(r"[^\u0020-\u007E\u0900-\u097F\u20B9\n]")
_STANDALONE_PAGE_NUM_RE = re.compile(r"^\s*\d{1,4}\s*$")
_PAGE_OF_RE = re.compile(r"(?i)\bpage\s+\d+\s*(?:of|/)\s*\d+\b")
_FRACTION_PAGE_RE = re.compile(r"^\s*\d+\s*/\s*\d+\s*$")
_HSPACE_RE = re.compile(r"[ \t]+")


def clean_extracted_pages(
    pages: list[dict[str, Any]],
    cleanup_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Clean extracted text for each page and add a 'cleaned_text' field.

    Preserves line breaks until after line-level page-number filtering, noise filtering,
    and cross-page repeated header/footer removal.
    """
    cfg = cleanup_config or {}
    remove_headers_footers = bool(cfg.get("remove_headers_footers", True))
    remove_page_numbers = bool(cfg.get("remove_page_numbers", True))
    collapse_whitespace = bool(cfg.get("collapse_whitespace", True))
    keep_only_eng_hin = bool(cfg.get("keep_only_eng_hin", True))
    min_line_length = int(cfg.get("min_line_length", 3))

    cleaned_pages: list[dict[str, Any]] = []

    for page in pages:
        parts = [str(page.get("text") or "")]
        parts.extend(str(item) for item in page.get("images_ocr", []) if item)
        raw = "\n".join(parts).replace("\r\n", "\n").replace("\r", "\n")

        if remove_page_numbers:
            raw = _PAGE_OF_RE.sub("", raw)

        if keep_only_eng_hin:
            raw = _NON_ENG_HIN_RE.sub(" ", raw)

        lines: list[str] = []
        for line in raw.split("\n"):
            if collapse_whitespace:
                line = _HSPACE_RE.sub(" ", line)
            line = line.strip()
            if not line:
                continue
            if remove_page_numbers and (
                _STANDALONE_PAGE_NUM_RE.match(line) or _FRACTION_PAGE_RE.match(line)
            ):
                continue
            if len(line) < min_line_length:
                continue
            lines.append(line)

        cleaned_pages.append({**page, "_lines": lines})

    # Second pass: strip lines repeated across >= 50% of pages (headers/footers)
    if remove_headers_footers and len(cleaned_pages) > 2:
        line_doc_counts: dict[str, int] = {}
        for page in cleaned_pages:
            for unique_line in set(page["_lines"]):
                line_doc_counts[unique_line] = line_doc_counts.get(unique_line, 0) + 1

        threshold = len(cleaned_pages) * 0.5
        repeated = {ln for ln, cnt in line_doc_counts.items() if cnt >= threshold}
        for page in cleaned_pages:
            page["_lines"] = [ln for ln in page["_lines"] if ln not in repeated]

    results: list[dict[str, Any]] = []
    for page in cleaned_pages:
        lines = page.pop("_lines")
        results.append({**page, "cleaned_text": "\n".join(lines).strip()})

    return results
