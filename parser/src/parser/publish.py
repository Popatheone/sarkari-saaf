"""Single validated path from an approved SQLite draft to website content."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from parser.config import PARSER_ROOT, REPO_ROOT
from parser.draft import Draft, DraftStatus, export_draft_yaml, truncation_review

JOBS_DIR = (REPO_ROOT / "src" / "content" / "jobs").resolve()
AUDIT_LOG = PARSER_ROOT / "data" / "publish-audit.jsonl"


def _run_node(script: str, target: Path, *, validate: bool) -> None:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is required for the website publication checks.")
    env = os.environ.copy()
    env["SARKARI_SAAF_STRICT_HOSTS"] = "true"
    if validate:
        env["SARKARI_SAAF_VALIDATE_FILE"] = str(target)
        env.pop("SARKARI_SAAF_LINK_CHECK_FILE", None)
    else:
        env["SARKARI_SAAF_LINK_CHECK_FILE"] = str(target)
        env.pop("SARKARI_SAAF_VALIDATE_FILE", None)
    try:
        result = subprocess.run(
            [node, str(REPO_ROOT / script)],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Publication check timed out: {script}") from exc
    if result.returncode != 0:
        raise RuntimeError(f"Publication check failed: {script} (exit {result.returncode}).")


def publish_draft_yaml(
    draft: Draft,
    out_dir: Path = JOBS_DIR,
    *,
    force: bool = False,
) -> Path:
    """Validate, link-check, audit, then atomically publish one draft.

    `force` only bypasses the approved-state check. It never bypasses omitted-page
    acknowledgement, schema/date/domain validation, link checking, or audit logging.
    """
    resolved_out = out_dir.resolve()
    if resolved_out != JOBS_DIR:
        raise ValueError("Publishing is restricted to src/content/jobs/.")
    if draft.status != DraftStatus.APPROVED and not force:
        raise ValueError("Draft must be approved before publishing (or use --force to bypass only this state check).")
    pages, acknowledged, _warnings = truncation_review(draft)
    if pages and not acknowledged:
        raise ValueError("Review and acknowledge omitted PDF pages before publishing.")

    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is required for the website publication checks.")

    with tempfile.TemporaryDirectory(prefix="sarkari-publish-") as temp:
        temp_path = Path(temp) / f"{draft_to_id(draft)}.yaml"
        temp_file = export_draft_yaml(draft, temp_path.parent)
        _run_node("scripts/validate.ts", temp_file, validate=True)
        _run_node("scripts/check-links.ts", temp_file, validate=False)

        content = temp_file.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        out_dir.mkdir(parents=True, exist_ok=True)
        destination = out_dir / temp_file.name
        if destination.exists():
            raise FileExistsError(
                f"{destination.name} already exists. Existing postings must be reviewed and edited directly."
            )

        AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "event": "publish_success",
            "draft_id": draft.id,
            "job_id": temp_file.stem,
            "sha256": digest,
            "at_utc": datetime.now(UTC).isoformat(),
            "checks": ["truncation_acknowledgement", "schema_dates_allowlist", "link_check"],
            "force_used": force,
        }
        temporary_destination = destination.with_suffix(destination.suffix + ".tmp")
        try:
            temporary_destination.write_bytes(content)
            os.replace(temporary_destination, destination)
            with AUDIT_LOG.open("a", encoding="utf-8") as audit:
                audit.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            temporary_destination.unlink(missing_ok=True)
            destination.unlink(missing_ok=True)
            raise
    return destination


def draft_to_id(draft: Draft) -> str:
    """Derive the writer's filename without publishing or changing draft data."""
    from parser.draft import draft_to_job_yaml

    return str(draft_to_job_yaml(draft)["id"])
