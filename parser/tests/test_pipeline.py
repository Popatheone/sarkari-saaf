"""Integration tests for the lean extraction pipeline."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import yaml
from reportlab.pdfgen import canvas

from parser.chunk import chunk_pages
from parser.clean import clean_extracted_pages
from parser.config import is_allowed_url
from parser.draft import (
    DraftStatus,
    export_draft_yaml,
    get_draft,
    init_db,
    list_drafts,
    set_draft_status,
)
from parser.extract import extract_text_from_pdf
from parser.llm import ExtractedFields, ExtractedPost
from parser.pipeline import run_pipeline


def _make_sample_pdf(path: Path) -> None:
    c = canvas.Canvas(str(path))
    for page_num in range(1, 4):
        c.drawString(50, 800, "REPEATED OFFICIAL HEADER LINE")
        c.drawString(
            50,
            750,
            f"HPPSC Assistant Professor Recruitment 2027 - Advertisement No. 05/2027 (Section {page_num})",
        )
        c.drawString(
            50,
            720,
            "Online applications are invited from eligible candidates. "
            "Application Start: 15 March 2027. Last Date: 15 April 2027.",
        )
        c.drawString(50, 690, "Total vacancies: 24 posts across various departments. Apply online at https://example.gov.in/apply")
        c.drawString(50, 40, f"Page {page_num} of 3")
        c.drawString(50, 20, str(page_num))
        c.showPage()
    c.save()


def test_clean_removes_repeated_headers_and_page_numbers() -> None:
    pages = [
        {
            "page": i,
            "text": (
                "COMMON HEADER\n"
                f"Unique body line for page {i} with enough text.\n"
                "Page 1 of 3\n"
                f"{i}\n"
                "x\n"
            ),
            "images_ocr": [],
            "source": "pypdf",
        }
        for i in range(1, 4)
    ]
    cleaned = clean_extracted_pages(pages)
    for idx, page in enumerate(cleaned, 1):
        text = page["cleaned_text"]
        assert "COMMON HEADER" not in text
        assert "Page 1 of 3" not in text
        assert f"Unique body line for page {idx}" in text
        assert "\nx\n" not in f"\n{text}\n"


def test_chunk_pages_tracks_pages_and_splits_oversized() -> None:
    pages = [
        {"page": 1, "cleaned_text": "A" * 1200},
        {"page": 2, "cleaned_text": "B" * 1200},
        {"page": 3, "cleaned_text": "C" * 200},
    ]
    chunks = chunk_pages(pages, max_chars=1500, overlap=200, min_chunk_chars=300)
    assert len(chunks) >= 2
    assert 1 in chunks[0]["pages"]
    assert all(isinstance(p, int) for ch in chunks for p in ch["pages"])


def test_allowed_url_filtering() -> None:
    rules = {
        "suffixes": [".gov.in", ".hp.gov.in"],
        "explicit": ["hpbose.org"],
        "sampleOnly": ["example.gov.in"],
    }
    assert is_allowed_url("https://hppsc.hp.gov.in/notice.pdf", rules)
    assert is_allowed_url("https://www.hpbose.org/files/test.pdf", rules)
    assert not is_allowed_url("https://malicious.example.com/notice.pdf", rules)
    assert not is_allowed_url("ftp://hppsc.hp.gov.in/notice.pdf", rules)


def test_end_to_end_pipeline_and_export(tmp_path: Path) -> None:
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    sample_pdf = pdf_dir / "sample.pdf"
    _make_sample_pdf(sample_pdf)
    sample_pdf.with_suffix(".meta.json").write_text(
        json.dumps(
            {
                "source_url": "https://example.gov.in/notifications/sample.pdf",
                "source_name": "Sample PSC",
            }
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "drafts.db"
    cache_dir = tmp_path / "cache"
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "ocr": {"enabled": False},
                "extraction": {"max_chunk_chars": 8000, "overlap_chars": 200, "min_chunk_chars": 100},
                "cleanup": {"remove_headers_footers": True, "remove_page_numbers": True},
                "paths": {"db_path": str(db_path), "cache_dir": str(cache_dir)},
            }
        ),
        encoding="utf-8",
    )

    def fake_extractor(chunks, config):
        assert len(chunks) >= 1
        assert "REPEATED OFFICIAL HEADER LINE" not in chunks[0]["text"]
        return [
            ExtractedFields(
                exam_name="Assistant Professor Recruitment 2027",
                organization="Sample PSC",
                start_date="15 March 2027",
                last_date="15 April 2027",
                posts=[ExtractedPost(post_name="Assistant Professor", category="UR", count=24)],
                apply_url="https://example.gov.in/apply",
                advertisement_number="05/2027",
                confidence=0.92,
            )
        ]

    # First run extracts and creates draft
    pages = extract_text_from_pdf(sample_pdf, ocr_config={"enabled": False})
    assert len(pages) == 3

    summary = asyncio.run(
        run_pipeline(
            config_path=cfg_path,
            limit=5,
            pdf_dir=pdf_dir,
            extractor_fn=fake_extractor,
        )
    )
    assert summary.processed == 1
    assert summary.skipped == 0
    assert summary.failed == 0

    # Second run skips already-processed hash
    summary_repeat = asyncio.run(
        run_pipeline(
            config_path=cfg_path,
            limit=5,
            pdf_dir=pdf_dir,
            extractor_fn=fake_extractor,
        )
    )
    assert summary_repeat.processed == 0
    assert summary_repeat.skipped == 1

    # Approve and export draft to YAML
    Session = init_db(db_path)
    with Session() as session:
        drafts = list_drafts(session, DraftStatus.PENDING)
        assert len(drafts) == 1
        draft_id = drafts[0].id
        set_draft_status(session, draft_id, DraftStatus.APPROVED)
        approved = get_draft(session, draft_id)
        assert approved is not None
        assert approved.status == DraftStatus.APPROVED

        out_dir = tmp_path / "jobs"
        yaml_path = export_draft_yaml(approved, out_dir)
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        assert data["id"] == "assistant-professor-recruitment-2027"
        assert data["organization"] == "Sample PSC"
        assert data["vacancies"] == 24
        assert data["importantDates"][0]["date"] == "2027-03-15"
        assert data["importantDates"][1]["date"] == "2027-04-15"
        assert len(data["links"]) == 2


def test_non_recruitment_auto_rejected(tmp_path: Path) -> None:
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    sample_pdf = pdf_dir / "weather.pdf"
    _make_sample_pdf(sample_pdf)

    db_path = tmp_path / "drafts.db"
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "ocr": {"enabled": False},
                "extraction": {"max_chunk_chars": 8000, "min_chunk_chars": 50},
                "paths": {"db_path": str(db_path), "cache_dir": str(tmp_path / "cache")},
            }
        ),
        encoding="utf-8",
    )

    def weather_extractor(chunks, config):
        return [
            ExtractedFields(
                is_recruitment=False,
                doc_type="weather",
                organization="IMD",
                confidence=0.9,
            )
        ]

    summary = asyncio.run(
        run_pipeline(config_path=cfg_path, limit=5, pdf_dir=pdf_dir, extractor_fn=weather_extractor)
    )
    assert summary.processed == 0
    assert summary.skipped == 1

    Session = init_db(db_path)
    with Session() as session:
        assert list_drafts(session, DraftStatus.PENDING) == []
        rejected = list_drafts(session, DraftStatus.REJECTED)
        assert len(rejected) == 1


def test_draft_yaml_normalizes_urls_and_dedupes_posts() -> None:
    from parser.draft import Draft, draft_to_job_yaml

    draft = Draft(
        pdf_hash="abcd1234",
        source_url="https://hpscb.bank.in/upload/notice.pdf",
        apply_url="www.hpscb.com",
        exam_name="System Analyst",
        organization="HPSCB",
        start_date="22/05/2025",
        last_date="11/06/2025",
        posts_json=json.dumps(
            [
                {"post_name": "System Analyst (Network Administrator)", "count": 1},
                {"post_name": "System Analyst (Network administrator)", "count": None},
            ]
        ),
    )
    job = draft_to_job_yaml(draft)
    assert len(job["links"]) == 1  # disallowed bare www.hpscb.com omitted
    assert len(job["vacancyBreakdown"]) == 1
    assert job["vacancyBreakdown"][0]["count"] == 1
    assert job["vacancies"] == 1

