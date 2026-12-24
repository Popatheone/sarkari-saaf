"""Smoke tests for the local parser web GUI server."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from parser.draft import DraftStatus, init_db, upsert_draft
from parser.gui import create_server


def _write_temp_config(tmp_path: Path) -> tuple[Path, Path, Path]:
    db_path = tmp_path / "drafts.db"
    inbox_dir = tmp_path / "inbox"
    export_dir = tmp_path / "jobs"
    inbox_dir.mkdir()
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "use_nemotron": False,
                "gemini": {"model": "test-model", "api_key_env": "TEST_GUI_KEY"},
                "paths": {
                    "db_path": str(db_path),
                    "inbox_dir": str(inbox_dir),
                    "pdfs_dir": str(tmp_path / "pdfs"),
                    "cache_dir": str(tmp_path / "cache"),
                    "sources_file": str(tmp_path / "sources.yaml"),
                },
            }
        ),
        encoding="utf-8",
    )
    return config_path, db_path, export_dir


def _request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_gui_server_lifecycle(tmp_path: Path, monkeypatch) -> None:
    config_path, db_path, export_dir = _write_temp_config(tmp_path)
    env_path = tmp_path / ".env"
    env_path.write_text("# existing comment\nOTHER_VAR=keepme\n", encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    Session = init_db(db_path)
    with Session() as session:
        draft = upsert_draft(
            session=session,
            pdf_hash="abc123def456",
            extractions=[
                {
                    "is_recruitment": True,
                    "exam_name": "Sample Clerk Recruitment 2027",
                    "organization": "Example Commission",
                    "start_date": "2027-03-01",
                    "last_date": "2027-03-31",
                    "posts": [{"post_name": "Clerk", "category": "General", "count": 10}],
                    "apply_url": "https://example.gov.in/apply",
                    "confidence": 0.92,
                }
            ],
            source_url="https://example.gov.in/notice.pdf",
            status=DraftStatus.PENDING,
        )
        draft_id = draft.id

    server = create_server(
        host="127.0.0.1",
        port=0,
        config_path=config_path,
        export_dir=export_dir,
        env_path=env_path,
    )
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "Sarkari Saaf" in html

        code, status = _request_json(base_url, "/api/status")
        assert code == 200
        assert status["counts"]["pending"] == 1

        code, listing = _request_json(base_url, "/api/drafts?status=pending")
        assert code == 200
        assert len(listing["drafts"]) == 1
        assert listing["drafts"][0]["id"] == draft_id

        code, detail = _request_json(base_url, f"/api/drafts/{draft_id}")
        assert code == 200
        assert "Sample Clerk Recruitment 2027" in detail["yaml_preview"]

        # Exporting before approval returns 400
        try:
            _request_json(base_url, f"/api/drafts/{draft_id}/export", method="POST", payload={})
            raise AssertionError("Expected HTTPError 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # Approve then export
        code, updated = _request_json(
            base_url,
            f"/api/drafts/{draft_id}/status",
            method="POST",
            payload={"status": "approved"},
        )
        assert code == 200
        assert updated["status"] == "approved"

        code, exported = _request_json(
            base_url, f"/api/drafts/{draft_id}/export", method="POST", payload={}
        )
        assert code == 200
        assert Path(exported["out_path"]).exists()

        # API key validation (unsupported key name & empty value)
        for bad_payload in (
            {"key_name": "ARBITRARY_VAR", "api_key": "secret1234"},
            {"key_name": "GEMINI_API_KEY", "api_key": "   "},
        ):
            try:
                _request_json(
                    base_url, "/api/settings/api-key", method="POST", payload=bad_payload
                )
                raise AssertionError("Expected HTTPError 400")
            except urllib.error.HTTPError as exc:
                assert exc.code == 400

        # Update API key safely and verify raw secret is never returned
        fake_key = "test-key-value-5678"
        code, saved = _request_json(
            base_url,
            "/api/settings/api-key",
            method="POST",
            payload={"key_name": "GEMINI_API_KEY", "api_key": fake_key},
        )
        assert code == 200
        assert saved["configured"] is True
        assert saved["hint"] == "••••5678"
        assert fake_key not in json.dumps(saved)
        env_text = env_path.read_text(encoding="utf-8")
        assert "OTHER_VAR=keepme" in env_text
        assert f"GEMINI_API_KEY={fake_key}" in env_text

        # Status endpoint returns masked hint only
        code, status_after = _request_json(base_url, "/api/status")
        assert code == 200
        assert status_after["api_keys"]["GEMINI_API_KEY"]["configured"] is True
        assert fake_key not in json.dumps(status_after)
    finally:
        server.shutdown()
        server.server_close()
