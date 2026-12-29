"""SQLite drafts queue, merging, and YAML export for Sarkari Saaf."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from enum import Enum as PyEnum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import DateTime, Enum, Float, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from parser.config import is_allowed_url, load_allowed_domains

IST = ZoneInfo("Asia/Kolkata")
SCALAR_FIELDS = (
    "exam_name",
    "organization",
    "start_date",
    "last_date",
    "apply_url",
    "advertisement_number",
)

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d %b %Y",
    "%d %B %Y",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
)


class Base(DeclarativeBase):
    pass


class DraftStatus(PyEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    PUBLISHED = "published"


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pdf_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source_url: Mapped[str] = mapped_column(String(500), default="")
    exam_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    organization: Mapped[str | None] = mapped_column(String(200), nullable=True)
    start_date: Mapped[str | None] = mapped_column(String(50), nullable=True)
    last_date: Mapped[str | None] = mapped_column(String(50), nullable=True)
    posts_json: Mapped[str] = mapped_column(Text, default="[]")
    apply_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    advertisement_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    raw_extraction_json: Mapped[str] = mapped_column(Text, default="[]")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[DraftStatus] = mapped_column(Enum(DraftStatus), default=DraftStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def init_db(db_path: Path) -> sessionmaker[Session]:
    """Initialize SQLite database and return a SQLAlchemy sessionmaker."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def merge_extractions(extractions: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge per-chunk extractions by taking highest-confidence non-null values."""
    if not extractions:
        return {field: None for field in SCALAR_FIELDS} | {"posts": [], "confidence": 0.0}

    ranked = sorted(extractions, key=lambda x: float(x.get("confidence") or 0.0), reverse=True)
    merged: dict[str, Any] = {}
    for field in SCALAR_FIELDS:
        merged[field] = next(
            (item[field] for item in ranked if item.get(field) not in (None, "", "null")),
            None,
        )

    posts_by_key: dict[str, dict[str, Any]] = {}
    for item in ranked:
        for post in item.get("posts") or []:
            if not isinstance(post, dict):
                continue
            name = (post.get("post_name") or post.get("category") or "").strip()
            norm_name = re.sub(r"\s+", " ", name).lower()
            category = (post.get("category") or "").strip().lower()
            key = f"{norm_name}|{category}"
            existing = posts_by_key.get(key)
            if existing is None or existing.get("count") is None and isinstance(post.get("count"), int):
                posts_by_key[key] = post

    # Also drop null-count duplicates when the same normalized post_name already has a counted entry
    counted_names = {
        re.sub(r"\s+", " ", (p.get("post_name") or "").strip()).lower()
        for p in posts_by_key.values()
        if isinstance(p.get("count"), int) and (p.get("post_name") or "").strip()
    }
    posts = [
        p
        for p in posts_by_key.values()
        if isinstance(p.get("count"), int)
        or re.sub(r"\s+", " ", (p.get("post_name") or "").strip()).lower() not in counted_names
    ]

    merged["posts"] = posts
    merged["confidence"] = max(float(item.get("confidence") or 0.0) for item in ranked)
    return merged


def upsert_draft(
    session: Session,
    pdf_hash: str,
    extractions: list[dict[str, Any]],
    source_url: str,
    organization_hint: str | None = None,
    status: DraftStatus | None = None,
) -> Draft:
    """Create or update a draft row for a given PDF SHA-256 hash."""
    merged = merge_extractions(extractions)
    draft = session.query(Draft).filter_by(pdf_hash=pdf_hash).first()
    if draft is None:
        draft = Draft(pdf_hash=pdf_hash, source_url=source_url)
    elif source_url:
        draft.source_url = source_url

    draft.exam_name = merged.get("exam_name")
    draft.organization = merged.get("organization") or organization_hint
    draft.start_date = merged.get("start_date")
    draft.last_date = merged.get("last_date")
    draft.apply_url = merged.get("apply_url")
    draft.advertisement_number = merged.get("advertisement_number")
    draft.posts_json = json.dumps(merged.get("posts") or [], ensure_ascii=False)
    draft.raw_extraction_json = json.dumps(extractions, ensure_ascii=False)
    draft.confidence = float(merged.get("confidence") or 0.0)
    if status is not None:
        draft.status = status

    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def get_draft(session: Session, draft_id: int) -> Draft | None:
    return session.get(Draft, draft_id)


def list_drafts(session: Session, status: DraftStatus | None = None) -> list[Draft]:
    query = session.query(Draft)
    if status is not None:
        query = query.filter_by(status=status)
    return query.order_by(Draft.created_at.desc()).all()


def set_draft_status(session: Session, draft_id: int, status: DraftStatus) -> Draft | None:
    draft = session.get(Draft, draft_id)
    if draft is None:
        return None
    draft.status = status
    now = datetime.now(UTC)
    if status in (DraftStatus.APPROVED, DraftStatus.REJECTED):
        draft.reviewed_at = now
    elif status == DraftStatus.PUBLISHED:
        draft.published_at = now
    session.commit()
    session.refresh(draft)
    return draft


def truncation_review(draft: Draft) -> tuple[list[int], bool, list[str]]:
    """Return omitted pages, acknowledgement state, and stored review warnings."""
    try:
        records = json.loads(draft.raw_extraction_json or "[]")
    except json.JSONDecodeError:
        records = []
    pages = sorted(
        {
            int(page)
            for item in records
            if isinstance(item, dict)
            for page in item.get("truncation_pages", [])
            if isinstance(page, int) and page > 0
        }
    )
    warnings = list(
        dict.fromkeys(
            warning
            for item in records
            if isinstance(item, dict)
            for warning in item.get("warnings", [])
            if isinstance(warning, str)
        )
    )
    acknowledged = not pages or all(
        bool(item.get("truncation_acknowledged"))
        for item in records
        if isinstance(item, dict) and item.get("truncation_pages")
    )
    return pages, acknowledged, warnings


def acknowledge_truncation(session: Session, draft_id: int) -> Draft | None:
    draft = session.get(Draft, draft_id)
    if draft is None:
        return None
    try:
        records = json.loads(draft.raw_extraction_json or "[]")
    except json.JSONDecodeError:
        records = []
    for item in records:
        if isinstance(item, dict) and item.get("truncation_pages"):
            item["truncation_acknowledged"] = True
    draft.raw_extraction_json = json.dumps(records, ensure_ascii=False)
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "recruitment-draft"


def _normalize_date_to_iso(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"\s+", " ", raw.strip())
    # Strip ordinal suffixes like 15th -> 15
    cleaned = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", cleaned, flags=re.IGNORECASE)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _normalize_url(raw: str | None) -> str | None:
    if not raw:
        return None
    url = raw.strip().rstrip(".,;)")
    if not url:
        return None
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        if "." in url and " " not in url:
            url = f"https://{url}"
        else:
            return None
    return url


def _dedupe_breakdown(posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    for post in posts:
        if not isinstance(post, dict):
            continue
        label = re.sub(r"\s+", " ", (post.get("post_name") or post.get("category") or "Post").strip())
        key = label.lower()
        count = post.get("count") if isinstance(post.get("count"), int) else None
        existing = by_name.get(key)
        if existing is None:
            by_name[key] = {"post": label, "count": count}
        elif existing["count"] is None and count is not None:
            existing["count"] = count
    return list(by_name.values())


def draft_to_job_yaml(draft: Draft) -> dict[str, Any]:
    """Map a Draft row to the Sarkari Saaf shared/job.schema.json format."""
    title = draft.exam_name or f"Recruitment Notice {draft.pdf_hash[:8]}"
    org = draft.organization or "Unknown Organization"
    today_ist = datetime.now(IST).strftime("%Y-%m-%d")
    allowed = load_allowed_domains()

    important_dates: list[dict[str, Any]] = []
    if draft.start_date:
        iso = _normalize_date_to_iso(draft.start_date)
        entry: dict[str, Any] = {"label": "Application Start", "type": "application-start"}
        if iso:
            entry["date"] = iso
        else:
            entry["note"] = draft.start_date
        important_dates.append(entry)

    if draft.last_date:
        iso = _normalize_date_to_iso(draft.last_date)
        entry = {"label": "Application Last Date", "type": "application-end"}
        if iso:
            entry["date"] = iso
        else:
            entry["note"] = draft.last_date
        important_dates.append(entry)

    if not important_dates:
        important_dates.append(
            {"label": "Notification Issued", "type": "notification", "note": "Check official PDF"}
        )

    links: list[dict[str, Any]] = []
    norm_source = _normalize_url(draft.source_url)
    if norm_source:
        links.append(
            {
                "label": "Official Notification (PDF)",
                "stage": "notification",
                "url": norm_source,
                "lastVerified": today_ist,
            }
        )
    norm_apply = _normalize_url(draft.apply_url)
    if norm_apply and norm_apply != norm_source and is_allowed_url(norm_apply, allowed):
        links.append(
            {
                "label": "Apply Online",
                "stage": "apply",
                "url": norm_apply,
                "lastVerified": today_ist,
            }
        )

    job: dict[str, Any] = {
        "id": _slugify(title)[:80].strip("-"),
        "title": title,
        "organization": org,
        "status": "auto",
        "importantDates": important_dates,
        "links": links,
    }
    if draft.advertisement_number:
        job["advertisementNumber"] = draft.advertisement_number

    posts = json.loads(draft.posts_json or "[]")
    if posts:
        breakdown = _dedupe_breakdown(posts)
        if breakdown:
            job["vacancyBreakdown"] = breakdown
            total = sum(item["count"] for item in breakdown if isinstance(item["count"], int))
            if total > 0:
                job["vacancies"] = total

    return job


def export_draft_yaml(draft: Draft, out_dir: Path) -> Path:
    """Write an approved draft as a YAML file in out_dir."""
    pages, acknowledged, _warnings = truncation_review(draft)
    if pages and not acknowledged:
        raise ValueError(
            "Publishing is blocked until omitted pages are reviewed and acknowledged: "
            + ", ".join(str(page) for page in pages)
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    job = draft_to_job_yaml(draft)
    out_path = out_dir / f"{job['id']}.yaml"
    out_path.write_text(
        yaml.safe_dump(job, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return out_path
