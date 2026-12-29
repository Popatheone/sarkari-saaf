from pathlib import Path

import pytest

from parser.draft import Draft, DraftStatus
from parser.publish import publish_draft_yaml


def build_draft(**changes) -> Draft:
    values = {
        "pdf_hash": "a" * 64,
        "source_url": "https://ssc.gov.in/notice.pdf",
        "exam_name": "Review notice",
        "organization": "SSC",
        "raw_extraction_json": "[]",
        "status": DraftStatus.PENDING,
    }
    values.update(changes)
    return Draft(**values)


def test_publish_is_restricted_to_website_jobs_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="restricted to src/content/jobs"):
        publish_draft_yaml(build_draft(), tmp_path, force=True)


def test_force_does_not_bypass_truncation_acknowledgement() -> None:
    draft = build_draft(
        raw_extraction_json=(
            '[{"truncation_pages":[24,25],"truncation_acknowledged":false}]'
        )
    )
    with pytest.raises(ValueError, match="acknowledge omitted PDF pages"):
        publish_draft_yaml(draft, force=True)


def test_publish_requires_approval_unless_force_is_explicit() -> None:
    with pytest.raises(ValueError, match="Draft must be approved"):
        publish_draft_yaml(build_draft())
