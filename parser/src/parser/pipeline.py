"""Orchestrator for fetch -> extract -> clean -> chunk -> llm -> draft."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from parser.chunk import chunk_pages
from parser.clean import clean_extracted_pages
from parser.config import load_allowed_domains, load_config, load_sources, resolve_path
from parser.draft import Draft, DraftStatus, init_db, upsert_draft
from parser.extract import extract_text_from_pdf
from parser.fetch import fetch_new_pdfs, list_local_pdfs
from parser.llm import ExtractedFields, extract_chunks

ExtractorFn = Callable[[list[dict[str, Any]], dict[str, Any]], list[ExtractedFields]]


@dataclass
class PipelineSummary:
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    draft_ids: list[int] | None = None

    def __post_init__(self) -> None:
        if self.draft_ids is None:
            self.draft_ids = []


async def run_pipeline(
    config_path: str | Path | None = None,
    limit: int = 10,
    pdf_dir: Path | None = None,
    from_inbox: bool = False,
    reprocess: bool = False,
    extractor_fn: ExtractorFn | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> PipelineSummary:
    """Run the full extraction pipeline and save results to the SQLite drafts table."""
    config = load_config(config_path)
    paths_cfg = config.get("paths", {})
    extraction_cfg = config.get("extraction", {})

    db_path = resolve_path(paths_cfg.get("db_path", "data/drafts.db"))
    cache_dir = resolve_path(paths_cfg.get("cache_dir", "data/cache"))
    Session = init_db(db_path)
    extract_fn = extractor_fn or extract_chunks

    def _log(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    if pdf_dir is not None:
        items = list_local_pdfs(pdf_dir)
    elif from_inbox:
        inbox_dir = resolve_path(paths_cfg.get("inbox_dir", "inbox"))
        items = list_local_pdfs(inbox_dir)
    else:
        target_pdfs_dir = resolve_path(paths_cfg.get("pdfs_dir", "data/pdfs"))
        sources = load_sources(paths_cfg.get("sources_file", "sources.yaml"))
        allowed = load_allowed_domains(paths_cfg.get("allowed_domains_file"))
        items = await fetch_new_pdfs(sources, target_pdfs_dir, allowed, config.get("fetch", {}))
        # Also pick up any previously fetched PDFs in data/pdfs that aren't drafted yet
        known = {item.pdf_hash for item in items}
        for local in list_local_pdfs(target_pdfs_dir):
            if local.pdf_hash not in known:
                items.append(local)

    summary = PipelineSummary()
    items = items[:limit] if limit > 0 else items

    with Session() as session:
        for item in items:
            if not reprocess and session.query(Draft).filter_by(pdf_hash=item.pdf_hash).first():
                summary.skipped += 1
                continue

            try:
                pages = extract_text_from_pdf(
                    item.path,
                    ocr_config=config.get("ocr", {}),
                    cache_dir=cache_dir,
                    pdf_hash=item.pdf_hash,
                )
                pages = clean_extracted_pages(pages, cleanup_config=config.get("cleanup", {}))
                chunks = chunk_pages(
                    pages,
                    max_chars=int(extraction_cfg.get("max_chunk_chars", 8000)),
                    overlap=int(extraction_cfg.get("overlap_chars", 500)),
                    min_chunk_chars=int(extraction_cfg.get("min_chunk_chars", 500)),
                )
                if not chunks:
                    summary.skipped += 1
                    _log(f"- Skipped (no text): {item.path.name}")
                    continue

                max_chunks = int(extraction_cfg.get("max_chunks_per_pdf", 3))
                if max_chunks > 0:
                    chunks = chunks[:max_chunks]

                stop_non_rec = bool(extraction_cfg.get("stop_if_non_recruitment", True))
                if extractor_fn is not None:
                    extractions = extractor_fn(chunks, config)
                else:
                    extractions = extract_fn(
                        chunks,
                        config,
                        organization_hint=item.organization,
                        stop_if_non_recruitment=stop_non_rec,
                    )

                is_rec = any(e.is_recruitment for e in extractions)
                draft_status = DraftStatus.PENDING if is_rec else DraftStatus.REJECTED
                draft = upsert_draft(
                    session=session,
                    pdf_hash=item.pdf_hash,
                    extractions=[e.model_dump() for e in extractions],
                    source_url=item.source_url,
                    organization_hint=item.organization,
                    status=draft_status,
                )
                if is_rec:
                    summary.processed += 1
                    summary.draft_ids.append(draft.id)
                    _log(f"✓ Draft #{draft.id} created: {draft.exam_name or item.path.name}")
                else:
                    doc_type = extractions[0].doc_type or "non-recruitment"
                    summary.skipped += 1
                    _log(f"⊘ Auto-rejected ({doc_type}): {item.path.name}")
            except Exception as exc:  # noqa: BLE001
                summary.failed += 1
                _log(f"✗ Failed {item.path.name}: {exc}")

    return summary
