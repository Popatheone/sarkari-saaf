"""Lightweight local web GUI for the Sarkari Saaf recruitment parser.

Uses only Python's standard library (http.server + threading) with zero extra
dependencies. Serves a single-page interface on localhost (127.0.0.1) to run
the extraction pipeline, watch live logs, review/approve/reject drafts, and
export approved postings to src/content/jobs/.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import re
import secrets
import threading
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import yaml

from parser.config import PARSER_ROOT, REPO_ROOT, load_config, load_env, load_sources, resolve_path
from parser.draft import (
    Draft,
    DraftStatus,
    acknowledge_truncation,
    draft_to_job_yaml,
    get_draft,
    init_db,
    list_drafts,
    set_draft_status,
    truncation_review,
)
from parser.fetch import list_local_pdfs
from parser.pipeline import run_pipeline
from parser.publish import publish_draft_yaml

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_EXPORT_DIR = REPO_ROOT / "src" / "content" / "jobs"
_DRAFT_ID_RE = re.compile(r"^/api/drafts/(\d+)$")
_DRAFT_STATUS_RE = re.compile(r"^/api/drafts/(\d+)/status$")
_DRAFT_EXPORT_RE = re.compile(r"^/api/drafts/(\d+)/export$")
_DRAFT_TRUNCATION_RE = re.compile(r"^/api/drafts/(\d+)/ack-truncation$")
_ALLOWED_API_KEY_ENVS = ("GEMINI_API_KEY", "NVIDIA_API_KEY")


def _mask_secret(value: str | None) -> str | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) <= 6:
        return "••••"
    return f"••••{stripped[-4:]}"


def _upsert_env_key(env_path: Path, key_name: str, key_value: str) -> None:
    """Update or append a single KEY=VALUE entry in a .env file safely."""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    prefix = f"{key_name}="
    new_line = f"{key_name}={key_value}"
    updated = False
    out_lines: list[str] = []
    for line in lines:
        if line.strip().startswith(prefix):
            out_lines.append(new_line)
            updated = True
        else:
            out_lines.append(line)
    if not updated:
        if out_lines and out_lines[-1].strip():
            out_lines.append("")
        out_lines.append(new_line)

    env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


@dataclass
class RunState:
    """Thread-safe state for the background pipeline runner."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    running: bool = False
    mode: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    logs: list[str] = field(default_factory=list)
    summary: dict[str, Any] | None = None
    error: str | None = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "running": self.running,
                "mode": self.mode,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "logs": list(self.logs),
                "summary": dict(self.summary) if self.summary else None,
                "error": self.error,
            }

    def append_log(self, message: str) -> None:
        timestamp = datetime.now(IST).strftime("%H:%M:%S")
        with self.lock:
            self.logs.append(f"[{timestamp}] {message}")
            if len(self.logs) > 500:
                self.logs = self.logs[-500:]


def _serialize_draft_summary(draft: Draft) -> dict[str, Any]:
    try:
        posts = json.loads(draft.posts_json or "[]")
    except json.JSONDecodeError:
        posts = []
    return {
        "id": draft.id,
        "exam_name": draft.exam_name or f"Draft #{draft.id}",
        "organization": draft.organization or "",
        "start_date": draft.start_date,
        "last_date": draft.last_date,
        "advertisement_number": draft.advertisement_number,
        "source_url": draft.source_url,
        "apply_url": draft.apply_url,
        "posts_count": len(posts),
        "confidence": round(float(draft.confidence or 0.0), 2),
        "status": draft.status.value,
        "pdf_hash": draft.pdf_hash[:12],
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
    }


def _serialize_draft_detail(draft: Draft) -> dict[str, Any]:
    try:
        posts = json.loads(draft.posts_json or "[]")
    except json.JSONDecodeError:
        posts = []
    try:
        raw_extraction = json.loads(draft.raw_extraction_json or "[]")
    except json.JSONDecodeError:
        raw_extraction = []

    job_preview = draft_to_job_yaml(draft)
    yaml_preview = yaml.safe_dump(job_preview, sort_keys=False, allow_unicode=True)

    return _serialize_draft_summary(draft) | {
        "full_pdf_hash": draft.pdf_hash,
        "posts": posts,
        "job_preview": job_preview,
        "yaml_preview": yaml_preview,
        "raw_extraction": raw_extraction,
        "truncation_pages": truncation_review(draft)[0],
        "truncation_acknowledged": truncation_review(draft)[1],
        "warnings": truncation_review(draft)[2],
        "reviewed_at": draft.reviewed_at.isoformat() if draft.reviewed_at else None,
        "published_at": draft.published_at.isoformat() if draft.published_at else None,
    }


class ParserGUIApp:
    """Shared state and actions behind the HTTP handler."""

    def __init__(
        self,
        config_path: Path | None = None,
        export_dir: Path | None = None,
        env_path: Path | None = None,
    ) -> None:
        self.config_path = config_path
        self.export_dir = export_dir or DEFAULT_EXPORT_DIR
        self.env_path = env_path or (PARSER_ROOT / ".env")
        self.run_state = RunState()
        self.sessions: dict[str, str] = {}
        self.sessions_lock = threading.Lock()
        self.remote_access_token: str | None = None

    def _get_session_factory(self):
        config = load_config(self.config_path)
        db_path = resolve_path(config.get("paths", {}).get("db_path", "data/drafts.db"))
        return init_db(db_path), config

    def get_status(self) -> dict[str, Any]:
        Session, config = self._get_session_factory()
        paths_cfg = config.get("paths", {})
        inbox_dir = resolve_path(paths_cfg.get("inbox_dir", "inbox"))
        pdfs_dir = resolve_path(paths_cfg.get("pdfs_dir", "data/pdfs"))
        use_nemotron = bool(config.get("use_nemotron", False))
        if use_nemotron:
            provider = "NVIDIA Nemotron"
            model = config.get("nemotron", {}).get("model", "")
            key_env = config.get("nemotron", {}).get("api_key_env", "NVIDIA_API_KEY")
        else:
            provider = "Google Gemini"
            model = config.get("gemini", {}).get("model", "")
            key_env = config.get("gemini", {}).get("api_key_env", "GEMINI_API_KEY")

        counts = {s.value: 0 for s in DraftStatus}
        with Session() as session:
            all_drafts = list_drafts(session, None)
            for d in all_drafts:
                counts[d.status.value] = counts.get(d.status.value, 0) + 1

        try:
            inbox_count = len(list_local_pdfs(inbox_dir))
        except Exception:  # noqa: BLE001
            inbox_count = 0

        try:
            pdfs_count = len(list_local_pdfs(pdfs_dir))
        except Exception:  # noqa: BLE001
            pdfs_count = 0

        try:
            sources_count = len(load_sources(paths_cfg.get("sources_file", "sources.yaml")))
        except Exception:  # noqa: BLE001
            sources_count = 0

        api_keys = {
            name: {
                "configured": bool(os.environ.get(name, "").strip()),
                "hint": _mask_secret(os.environ.get(name)),
            }
            for name in _ALLOWED_API_KEY_ENVS
        }

        return {
            "provider": provider,
            "model": model,
            "api_key_env": key_env,
            "api_key_configured": bool(os.environ.get(key_env, "").strip()),
            "api_key_hint": _mask_secret(os.environ.get(key_env)),
            "api_keys": api_keys,
            "counts": counts,
            "total_drafts": len(all_drafts),
            "inbox_count": inbox_count,
            "inbox_dir": str(inbox_dir),
            "pdfs_count": pdfs_count,
            "sources_count": sources_count,
            "export_dir": str(self.export_dir),
            "run": self.run_state.snapshot(),
        }

    def update_api_key(self, key_name: str, api_key: str) -> tuple[dict[str, Any], int]:
        name = (key_name or "").strip().upper()
        if not name:
            config = load_config(self.config_path)
            if bool(config.get("use_nemotron", False)):
                name = str(config.get("nemotron", {}).get("api_key_env", "NVIDIA_API_KEY"))
            else:
                name = str(config.get("gemini", {}).get("api_key_env", "GEMINI_API_KEY"))

        if name not in _ALLOWED_API_KEY_ENVS:
            return (
                {"error": f"Unsupported key '{name}'. Allowed: {', '.join(_ALLOWED_API_KEY_ENVS)}."},
                HTTPStatus.BAD_REQUEST,
            )

        cleaned = api_key.strip()
        if not cleaned:
            return {"error": "API key cannot be empty."}, HTTPStatus.BAD_REQUEST
        if "\n" in cleaned or "\r" in cleaned:
            return {"error": "API key must be a single line."}, HTTPStatus.BAD_REQUEST

        _upsert_env_key(self.env_path, name, cleaned)
        os.environ[name] = cleaned
        return (
            {
                "updated": True,
                "key_name": name,
                "configured": True,
                "hint": _mask_secret(cleaned),
            },
            HTTPStatus.OK,
        )

    def list_drafts(self, status_filter: str) -> list[dict[str, Any]]:
        Session, _ = self._get_session_factory()
        normalized = (status_filter or "pending").strip().lower()
        filter_enum = None if normalized == "all" else DraftStatus(normalized)
        with Session() as session:
            drafts = list_drafts(session, filter_enum)
            return [_serialize_draft_summary(d) for d in drafts]

    def get_draft(self, draft_id: int) -> dict[str, Any] | None:
        Session, _ = self._get_session_factory()
        with Session() as session:
            draft = get_draft(session, draft_id)
            return _serialize_draft_detail(draft) if draft else None

    def update_status(self, draft_id: int, status_value: str) -> dict[str, Any] | None:
        target = DraftStatus(status_value.strip().lower())
        Session, _ = self._get_session_factory()
        with Session() as session:
            draft = set_draft_status(session, draft_id, target)
            return _serialize_draft_detail(draft) if draft else None

    def export_draft(self, draft_id: int, force: bool = False) -> tuple[dict[str, Any], int]:
        Session, _ = self._get_session_factory()
        with Session() as session:
            draft = get_draft(session, draft_id)
            if not draft:
                return {"error": f"Draft #{draft_id} not found."}, HTTPStatus.NOT_FOUND
            if draft.status != DraftStatus.APPROVED and not force:
                return (
                    {
                        "error": (
                            f"Draft #{draft_id} has status '{draft.status.value}'. "
                            "Approve it first or enable force export."
                        )
                    },
                    HTTPStatus.BAD_REQUEST,
                )
            try:
                out_path = publish_draft_yaml(draft, self.export_dir, force=force)
            except (ValueError, RuntimeError, OSError) as exc:
                pages, _acknowledged, _warnings = truncation_review(draft)
                return ({"error": str(exc), "pages": pages}, HTTPStatus.BAD_REQUEST)
            updated = set_draft_status(session, draft_id, DraftStatus.PUBLISHED)
            return (
                {
                    "out_path": str(out_path),
                    "draft": _serialize_draft_detail(updated) if updated else None,
                },
                HTTPStatus.OK,
            )

    def acknowledge_truncation(self, draft_id: int) -> tuple[dict[str, Any], int]:
        Session, _ = self._get_session_factory()
        with Session() as session:
            draft = acknowledge_truncation(session, draft_id)
            if not draft:
                return {"error": "Draft not found."}, HTTPStatus.NOT_FOUND
            return _serialize_draft_detail(draft), HTTPStatus.OK

    def start_run(
        self,
        mode: str,
        limit: int = 10,
        pdf_dir: str = "",
        reprocess: bool = False,
    ) -> tuple[dict[str, Any], int]:
        mode = mode.strip().lower()
        if mode not in {"inbox", "sources", "local"}:
            return {"error": "Invalid mode. Use inbox, sources, or local."}, HTTPStatus.BAD_REQUEST

        local_dir: Path | None = None
        if mode == "local":
            if not pdf_dir.strip():
                return {"error": "Please enter a local folder path."}, HTTPStatus.BAD_REQUEST
            local_dir = Path(pdf_dir.strip()).expanduser()
            if not local_dir.exists() or not local_dir.is_dir():
                return {"error": f"Folder not found: {local_dir}"}, HTTPStatus.BAD_REQUEST

        limit_int = max(0, int(limit))

        with self.run_state.lock:
            if self.run_state.running:
                return {"error": "A parser run is already in progress."}, HTTPStatus.CONFLICT
            self.run_state.running = True
            self.run_state.mode = mode
            self.run_state.started_at = datetime.now(IST).isoformat()
            self.run_state.finished_at = None
            self.run_state.logs = []
            self.run_state.summary = None
            self.run_state.error = None

        self.run_state.append_log(
            f"Starting parser run (mode={mode}, limit={limit_int or 'all'}, reprocess={reprocess})"
        )

        def _worker() -> None:
            try:
                summary = asyncio.run(
                    run_pipeline(
                        config_path=self.config_path,
                        limit=limit_int,
                        pdf_dir=local_dir,
                        from_inbox=(mode == "inbox"),
                        reprocess=reprocess,
                        on_progress=self.run_state.append_log,
                    )
                )
                with self.run_state.lock:
                    self.run_state.summary = {
                        "processed": summary.processed,
                        "skipped": summary.skipped,
                        "failed": summary.failed,
                        "draft_ids": summary.draft_ids or [],
                    }
                self.run_state.append_log(
                    f"Done: processed={summary.processed}, "
                    f"skipped={summary.skipped}, failed={summary.failed}"
                )
            except Exception as exc:  # noqa: BLE001
                with self.run_state.lock:
                    self.run_state.error = str(exc)
                self.run_state.append_log(f"Run failed: {exc}")
            finally:
                with self.run_state.lock:
                    self.run_state.running = False
                    self.run_state.finished_at = datetime.now(IST).isoformat()

        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True, "run": self.run_state.snapshot()}, HTTPStatus.ACCEPTED


def _make_handler(gui_app: ParserGUIApp):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Silence default per-request stderr noise.
            return

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html: str, session_id: str | None = None) -> None:
            body = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            )
            if session_id:
                self.send_header(
                    "Set-Cookie",
                    f"sarkari_parser_session={session_id}; Path=/; HttpOnly; SameSite=Strict",
                )
            self.end_headers()
            self.wfile.write(body)

        def _valid_host(self) -> bool:
            raw = self.headers.get("Host", "")
            try:
                parsed = urlparse(f"//{raw}")
                host = (parsed.hostname or "").lower().strip(".")
                port = parsed.port
            except ValueError:
                return False
            allowed_hosts = {"localhost", "127.0.0.1"}
            bound_host = str(self.server.server_address[0]).lower().strip("[]")
            if bound_host not in {"0.0.0.0", "::"}:
                allowed_hosts.add(bound_host)
            return host in allowed_hosts and port == int(self.server.server_address[1])

        def _valid_remote_token(self) -> bool:
            expected = gui_app.remote_access_token
            if expected is None:
                return True
            supplied = self.headers.get("Authorization", "")
            prefix = "Bearer "
            return supplied.startswith(prefix) and hmac.compare_digest(
                supplied[len(prefix):], expected
            )

        def _session_and_csrf(self) -> tuple[str, str] | None:
            cookie = self.headers.get("Cookie", "")
            match = re.search(r"(?:^|;\s*)sarkari_parser_session=([A-Za-z0-9_-]+)", cookie)
            if not match:
                return None
            session_id = match.group(1)
            with gui_app.sessions_lock:
                csrf = gui_app.sessions.get(session_id)
            return (session_id, csrf) if csrf else None

        def _same_origin_post(self) -> bool:
            host = self.headers.get("Host", "")
            candidate = self.headers.get("Origin") or self.headers.get("Referer")
            if not candidate:
                return False
            try:
                parsed = urlparse(candidate)
                return parsed.scheme == "http" and parsed.netloc.lower() == host.lower()
            except ValueError:
                return False

        def _reject(self, status: int, message: str) -> None:
            self._send_json({"error": message}, status)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            if length > 1_048_576:
                raise ValueError("Request body exceeds the 1 MiB limit.")
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("JSON body must be an object.")
            return payload

        def do_GET(self) -> None:
            if not self._valid_host():
                self._reject(HTTPStatus.BAD_REQUEST, "Invalid Host header.")
                return
            parsed = urlparse(self.path)
            path = parsed.path
            if path != "/" and not self._valid_remote_token():
                self._reject(HTTPStatus.UNAUTHORIZED, "Remote access token required.")
                return

            if path == "/":
                session = self._session_and_csrf()
                if session is None:
                    session_id = secrets.token_urlsafe(24)
                    csrf = secrets.token_urlsafe(32)
                    with gui_app.sessions_lock:
                        gui_app.sessions[session_id] = csrf
                        if len(gui_app.sessions) > 1000:
                            gui_app.sessions.pop(next(iter(gui_app.sessions)))
                    session = (session_id, csrf)
                session_id, csrf = session
                html = _INDEX_HTML.replace(
                    "<!-- CSRF_META -->",
                    f'<meta name="csrf-token" content="{csrf}">',
                )
                self._send_html(html, session_id)
                return

            if path == "/api/status":
                self._send_json(gui_app.get_status())
                return

            if path == "/api/run/status":
                self._send_json(gui_app.run_state.snapshot())
                return

            if path == "/api/drafts":
                qs = parse_qs(parsed.query)
                status_filter = qs.get("status", ["pending"])[0]
                try:
                    drafts = gui_app.list_drafts(status_filter)
                except ValueError:
                    self._send_json({"error": "Invalid status filter."}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"drafts": drafts})
                return

            match = _DRAFT_ID_RE.match(path)
            if match:
                draft = gui_app.get_draft(int(match.group(1)))
                if not draft:
                    self._send_json({"error": "Draft not found."}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(draft)
                return

            self._send_json({"error": "Not found."}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if not self._valid_host():
                self._reject(HTTPStatus.BAD_REQUEST, "Invalid Host header.")
                return
            if not self._valid_remote_token():
                self._reject(HTTPStatus.UNAUTHORIZED, "Remote access token required.")
                return
            if not self._same_origin_post():
                self._reject(HTTPStatus.FORBIDDEN, "Cross-origin request blocked.")
                return
            session = self._session_and_csrf()
            supplied_csrf = self.headers.get("X-CSRF-Token", "")
            if session is None or not hmac.compare_digest(supplied_csrf, session[1]):
                self._reject(HTTPStatus.FORBIDDEN, "CSRF token missing or invalid.")
                return
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                self._send_json({"error": "Invalid JSON body."}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/settings/api-key":
                key_name = str(body.get("key_name", ""))
                api_key = str(body.get("api_key", ""))
                payload, code = gui_app.update_api_key(key_name=key_name, api_key=api_key)
                self._send_json(payload, code)
                return

            if path == "/api/run":
                mode = str(body.get("mode", "inbox"))
                try:
                    limit = int(body.get("limit", 10))
                except (TypeError, ValueError):
                    self._send_json({"error": "Limit must be a number."}, HTTPStatus.BAD_REQUEST)
                    return
                pdf_dir = str(body.get("pdf_dir", ""))
                reprocess = bool(body.get("reprocess", False))
                payload, code = gui_app.start_run(
                    mode=mode, limit=limit, pdf_dir=pdf_dir, reprocess=reprocess
                )
                self._send_json(payload, code)
                return

            status_match = _DRAFT_STATUS_RE.match(path)
            if status_match:
                draft_id = int(status_match.group(1))
                new_status = str(body.get("status", ""))
                try:
                    updated = gui_app.update_status(draft_id, new_status)
                except ValueError:
                    self._send_json({"error": "Invalid status value."}, HTTPStatus.BAD_REQUEST)
                    return
                if not updated:
                    self._send_json({"error": "Draft not found."}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(updated)
                return

            truncation_match = _DRAFT_TRUNCATION_RE.match(path)
            if truncation_match:
                payload, code = gui_app.acknowledge_truncation(int(truncation_match.group(1)))
                self._send_json(payload, code)
                return

            export_match = _DRAFT_EXPORT_RE.match(path)
            if export_match:
                draft_id = int(export_match.group(1))
                force = bool(body.get("force", False))
                payload, code = gui_app.export_draft(draft_id, force=force)
                self._send_json(payload, code)
                return

            self._send_json({"error": "Not found."}, HTTPStatus.NOT_FOUND)

    return Handler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    config_path: Path | None = None,
    export_dir: Path | None = None,
    env_path: Path | None = None,
    allow_remote: bool = False,
    access_token: str | None = None,
) -> ThreadingHTTPServer:
    """Create the ThreadingHTTPServer without starting its loop."""
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host.lower() == "localhost"
    configured_token: str | None = None
    if host in {"0.0.0.0", "::"}:
        raise ValueError("Bind to a specific interface; wildcard Host validation is not supported.")
    if not is_loopback:
        load_env(env_path)
        configured_token = access_token or os.environ.get("SARKARI_GUI_ACCESS_TOKEN", "").strip()
        if not allow_remote or not configured_token:
            raise ValueError("Non-loopback bind requires --allow-remote and SARKARI_GUI_ACCESS_TOKEN.")
    gui_app = ParserGUIApp(config_path=config_path, export_dir=export_dir, env_path=env_path)
    gui_app.remote_access_token = configured_token
    return ThreadingHTTPServer((host, port), _make_handler(gui_app))


def serve_gui(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    config_path: Path | None = None,
    export_dir: Path | None = None,
    allow_remote: bool = False,
) -> None:
    """Start the local web GUI server and optionally open it in the browser."""
    server = create_server(
        host=host,
        port=port,
        config_path=config_path,
        export_dir=export_dir,
        allow_remote=allow_remote,
    )
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"Sarkari Saaf Parser GUI running at {url}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping parser GUI...")
    finally:
        server.server_close()


_INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <!-- CSRF_META -->
  <title>Sarkari Saaf — Parser Console</title>
  <style>
    :root {
      --bg: #f6f7f9;
      --surface: #ffffff;
      --surface-subtle: #f0f2f5;
      --border: #d8dee6;
      --border-strong: #b9c3cf;
      --text: #18212b;
      --text-muted: #526071;
      --accent: #1d4ed8;
      --accent-hover: #1e40af;
      --accent-soft: #e8efff;
      --ok: #15803d;
      --ok-soft: #dcfce7;
      --warn: #b45309;
      --warn-soft: #fef3c7;
      --danger: #b91c1c;
      --danger-soft: #fee2e2;
      --radius: 8px;
      --font: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
    }

    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: var(--font);
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
      font-size: 14px;
    }

    .topbar {
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      padding: 14px 24px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      flex-wrap: wrap;
    }
    .brand {
      display: flex;
      align-items: baseline;
      gap: 10px;
    }
    .brand h1 {
      margin: 0;
      font-size: 18px;
      font-weight: 700;
      letter-spacing: -0.01em;
    }
    .brand span {
      color: var(--text-muted);
      font-size: 13px;
    }
    .status-pills {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      background: var(--surface-subtle);
      color: var(--text-muted);
      border: 1px solid var(--border);
    }
    .pill.ok { background: var(--ok-soft); color: var(--ok); border-color: #bbf7d0; }
    .pill.warn { background: var(--warn-soft); color: var(--warn); border-color: #fde68a; }
    .pill.running { background: var(--accent-soft); color: var(--accent); border-color: #bfdbfe; }

    .container {
      max-width: 1360px;
      margin: 0 auto;
      padding: 20px 24px 40px;
      display: grid;
      gap: 20px;
    }

    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 18px 20px;
    }
    .card-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 14px;
      flex-wrap: wrap;
    }
    .card-title {
      margin: 0;
      font-size: 15px;
      font-weight: 700;
    }
    .muted { color: var(--text-muted); font-size: 12px; }

    .metrics {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: 12px;
    }
    .metric {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 12px 14px;
    }
    .metric-label { font-size: 12px; color: var(--text-muted); }
    .metric-value { font-size: 22px; font-weight: 700; margin-top: 2px; }

    .run-controls {
      display: flex;
      align-items: flex-end;
      gap: 12px;
      flex-wrap: wrap;
    }
    .field {
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .field label {
      font-size: 12px;
      font-weight: 600;
      color: var(--text-muted);
    }
    select, input[type="number"], input[type="text"], input[type="search"] {
      height: 36px;
      padding: 0 10px;
      border: 1px solid var(--border-strong);
      border-radius: 6px;
      background: var(--surface);
      color: var(--text);
      font-family: var(--font);
      font-size: 13px;
    }
    select:focus, input:focus {
      outline: 2px solid var(--accent-soft);
      border-color: var(--accent);
    }
    .checkbox-field {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 36px;
      font-size: 13px;
      color: var(--text);
      cursor: pointer;
    }

    button {
      height: 36px;
      padding: 0 14px;
      border-radius: 6px;
      border: 1px solid var(--border-strong);
      background: var(--surface);
      color: var(--text);
      font-family: var(--font);
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      transition: background 0.12s ease, border-color 0.12s ease;
    }
    button:hover:not(:disabled) { background: var(--surface-subtle); }
    button:disabled { opacity: 0.55; cursor: not-allowed; }
    button.primary {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }
    button.primary:hover:not(:disabled) { background: var(--accent-hover); }
    button.success {
      background: var(--ok);
      border-color: var(--ok);
      color: #fff;
    }
    button.success:hover:not(:disabled) { background: #166534; }
    button.danger {
      background: var(--surface);
      border-color: #fca5a5;
      color: var(--danger);
    }
    button.danger:hover:not(:disabled) { background: var(--danger-soft); }
    button.small { height: 30px; padding: 0 10px; font-size: 12px; }

    .log-box {
      margin-top: 14px;
      background: #111827;
      color: #e5e7eb;
      font-family: var(--mono);
      font-size: 12px;
      line-height: 1.5;
      padding: 12px 14px;
      border-radius: 6px;
      max-height: 220px;
      overflow-y: auto;
      white-space: pre-wrap;
      word-break: break-word;
    }

    .tabs {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }
    .tab {
      height: 32px;
      padding: 0 12px;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: var(--surface-subtle);
      color: var(--text-muted);
      font-size: 12px;
      font-weight: 600;
    }
    .tab.active {
      background: var(--accent-soft);
      border-color: #bfdbfe;
      color: var(--accent);
    }

    .workspace {
      display: grid;
      grid-template-columns: minmax(0, 1.25fr) minmax(340px, 1fr);
      gap: 16px;
      align-items: start;
    }
    @media (max-width: 980px) {
      .workspace { grid-template-columns: 1fr; }
    }

    .table-wrap {
      overflow-x: auto;
      border: 1px solid var(--border);
      border-radius: 6px;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    th, td {
      text-align: left;
      padding: 9px 10px;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }
    th {
      background: var(--surface-subtle);
      color: var(--text-muted);
      font-weight: 600;
      font-size: 12px;
      white-space: nowrap;
    }
    tbody tr { cursor: pointer; }
    tbody tr:hover { background: #f8fafc; }
    tbody tr.selected { background: var(--accent-soft); }
    tbody tr:last-child td { border-bottom: none; }

    .badge {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      text-transform: capitalize;
    }
    .badge.pending { background: var(--warn-soft); color: var(--warn); }
    .badge.approved { background: var(--ok-soft); color: var(--ok); }
    .badge.rejected { background: var(--danger-soft); color: var(--danger); }
    .badge.published { background: var(--accent-soft); color: var(--accent); }

    .detail-panel {
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 16px;
      background: var(--surface);
    }
    .detail-empty {
      color: var(--text-muted);
      text-align: center;
      padding: 36px 12px;
    }
    .detail-meta {
      display: grid;
      grid-template-columns: 120px 1fr;
      gap: 6px 10px;
      font-size: 13px;
      margin: 12px 0;
    }
    .detail-meta dt { color: var(--text-muted); font-weight: 600; }
    .detail-meta dd { margin: 0; word-break: break-word; }
    .detail-meta a { color: var(--accent); text-decoration: none; }
    .detail-meta a:hover { text-decoration: underline; }

    .actions {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin: 12px 0 14px;
      padding: 12px 0;
      border-top: 1px solid var(--border);
      border-bottom: 1px solid var(--border);
    }

    pre.code {
      background: var(--surface-subtle);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 10px 12px;
      font-family: var(--mono);
      font-size: 12px;
      overflow-x: auto;
      max-height: 280px;
      margin: 6px 0 0;
      white-space: pre-wrap;
      word-break: break-word;
    }

    .toast {
      position: fixed;
      bottom: 20px;
      right: 20px;
      background: #18212b;
      color: #fff;
      padding: 10px 16px;
      border-radius: 6px;
      font-size: 13px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
      opacity: 0;
      pointer-events: none;
      transform: translateY(8px);
      transition: opacity 0.18s ease, transform 0.18s ease;
      max-width: 420px;
      z-index: 100;
    }
    .toast.show { opacity: 1; transform: translateY(0); }
    .toast.error { background: var(--danger); }
    .hidden { display: none !important; }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <h1>Sarkari Saaf</h1>
      <span>Local Parser Console</span>
    </div>
    <div class="status-pills">
      <span id="providerPill" class="pill">Loading...</span>
      <button id="keyPill" class="pill" type="button" style="height:auto; padding:4px 10px; cursor:pointer;" title="Click to change API key">Checking key...</button>
      <span id="runPill" class="pill">Idle</span>
    </div>
  </header>

  <main class="container">
    <section id="apiKeyCard" class="card hidden" aria-label="API Key Settings">
      <div class="card-header">
        <div>
          <h2 class="card-title">API Key Settings</h2>
          <div class="muted" id="apiKeyStatusText">Saved locally to parser/.env and applied immediately.</div>
        </div>
        <button id="closeApiKeyBtn" class="small" type="button">Close</button>
      </div>
      <form id="apiKeyForm" class="run-controls">
        <div class="field">
          <label for="keyNameSelect">Provider Key</label>
          <select id="keyNameSelect">
            <option value="GEMINI_API_KEY">Gemini (GEMINI_API_KEY)</option>
            <option value="NVIDIA_API_KEY">Nemotron (NVIDIA_API_KEY)</option>
          </select>
        </div>
        <div class="field" style="flex:1; min-width: 260px;">
          <label for="apiKeyInput">New API Key</label>
          <input id="apiKeyInput" type="password" autocomplete="off" placeholder="Paste new API key..." />
        </div>
        <label class="checkbox-field">
          <input id="showKeyCheck" type="checkbox" />
          Show
        </label>
        <button id="saveApiKeyBtn" class="primary" type="submit">Save Key</button>
      </form>
    </section>

    <section class="metrics" aria-label="Queue summary">
      <div class="metric">
        <div class="metric-label">Inbox PDFs</div>
        <div class="metric-value" id="mInbox">-</div>
      </div>
      <div class="metric">
        <div class="metric-label">Pending Review</div>
        <div class="metric-value" id="mPending">-</div>
      </div>
      <div class="metric">
        <div class="metric-label">Approved</div>
        <div class="metric-value" id="mApproved">-</div>
      </div>
      <div class="metric">
        <div class="metric-label">Published</div>
        <div class="metric-value" id="mPublished">-</div>
      </div>
      <div class="metric">
        <div class="metric-label">Rejected</div>
        <div class="metric-value" id="mRejected">-</div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Run Parser</h2>
          <div class="muted" id="runHint">Extract text and structured fields from PDFs into the draft review queue.</div>
        </div>
        <button id="refreshBtn" class="small" type="button">Refresh</button>
      </div>

      <form id="runForm" class="run-controls">
        <div class="field">
          <label for="modeSelect">Source Mode</label>
          <select id="modeSelect">
            <option value="inbox">Inbox folder (parser/inbox)</option>
            <option value="sources">Fetch from sources.yaml</option>
            <option value="local">Custom local folder</option>
          </select>
        </div>
        <div class="field hidden" id="localDirField">
          <label for="localDirInput">Folder Path</label>
          <input id="localDirInput" type="text" placeholder="D:\path\to\pdfs" style="min-width: 260px;" />
        </div>
        <div class="field">
          <label for="limitInput">Max PDFs (0 = all)</label>
          <input id="limitInput" type="number" min="0" max="500" value="10" style="width: 120px;" />
        </div>
        <label class="checkbox-field">
          <input id="reprocessCheck" type="checkbox" />
          Reprocess existing
        </label>
        <button id="runBtn" class="primary" type="submit">Run Parser</button>
      </form>

      <div id="logBox" class="log-box hidden"></div>
    </section>

    <section class="card">
      <div class="card-header">
        <div class="tabs" role="tablist" aria-label="Filter drafts by status">
          <button type="button" class="tab active" data-status="pending">Pending</button>
          <button type="button" class="tab" data-status="approved">Approved</button>
          <button type="button" class="tab" data-status="rejected">Rejected</button>
          <button type="button" class="tab" data-status="published">Published</button>
          <button type="button" class="tab" data-status="all">All</button>
        </div>
        <input id="searchInput" type="search" placeholder="Search exam, org, or ad no..." style="min-width: 240px;" />
      </div>

      <div class="workspace">
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Exam / Notice</th>
                <th>Dates</th>
                <th>Posts</th>
                <th>Conf.</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody id="draftsBody">
              <tr><td colspan="6" class="muted" style="text-align:center; padding: 20px;">Loading drafts...</td></tr>
            </tbody>
          </table>
        </div>

        <aside id="detailPanel" class="detail-panel">
          <div class="detail-empty">Select a draft from the list to inspect details, approve/reject, or export YAML.</div>
        </aside>
      </div>
    </section>
  </main>

  <div id="toast" class="toast" role="status" aria-live="polite"></div>

  <script>
    const state = {
      statusFilter: "pending",
      drafts: [],
      selectedId: null,
      pollTimer: null,
      toastTimer: null,
    };

    const $ = (id) => document.getElementById(id);

    function escapeHtml(value) {
      return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function safeUrl(raw) {
      if (!raw) return null;
      try {
        const parsed = new URL(raw);
        if (parsed.protocol === "http:" || parsed.protocol === "https:") {
          return parsed.href;
        }
      } catch (_) {}
      return null;
    }

    function showToast(message, isError = false) {
      const el = $("toast");
      el.textContent = message;
      el.classList.toggle("error", isError);
      el.classList.add("show");
      clearTimeout(state.toastTimer);
      state.toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
    }

    let remoteAccessToken = sessionStorage.getItem("sarkari-parser-access-token") || "";

    async function apiFetch(url, options = {}, prompted = false) {
      const headers = {
        "Content-Type": "application/json",
        "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')?.content || "",
        ...(options.headers || {}),
      };
      if (remoteAccessToken) headers.Authorization = `Bearer ${remoteAccessToken}`;
      const res = await fetch(url, { ...options, headers });
      if (res.status === 401 && !remoteAccessToken && !prompted) {
        const value = window.prompt("Enter the configured parser GUI access token:");
        if (value) {
          remoteAccessToken = value;
          sessionStorage.setItem("sarkari-parser-access-token", value);
          return apiFetch(url, options, true);
        }
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || `Request failed (${res.status})`);
      }
      return data;
    }

    function renderRunState(run) {
      const pill = $("runPill");
      const btn = $("runBtn");
      const box = $("logBox");

      if (run.running) {
        pill.textContent = `Running (${run.mode || ""})`;
        pill.className = "pill running";
        btn.disabled = true;
        btn.textContent = "Running...";
      } else {
        pill.textContent = run.error ? "Last run failed" : "Idle";
        pill.className = run.error ? "pill warn" : "pill";
        btn.disabled = false;
        btn.textContent = "Run Parser";
      }

      if (run.logs && run.logs.length > 0) {
        box.classList.remove("hidden");
        box.textContent = run.logs.join("\n");
        box.scrollTop = box.scrollHeight;
      }
    }

    async function loadStatus() {
      const data = await apiFetch("/api/status");
      state.apiKeys = data.api_keys || {};
      $("providerPill").textContent = `${data.provider}: ${data.model || "default"}`;
      const keyPill = $("keyPill");
      if (data.api_key_configured) {
        keyPill.textContent = `Key set (${data.api_key_hint || "••••"}) · Edit`;
        keyPill.className = "pill ok";
      } else {
        keyPill.textContent = "API key missing · Set";
        keyPill.className = "pill warn";
      }
      if (data.api_key_env && $("keyNameSelect")) {
        $("keyNameSelect").value = data.api_key_env;
      }
      updateApiKeyStatusText();

      $("mInbox").textContent = data.inbox_count;
      $("mPending").textContent = data.counts.pending ?? 0;
      $("mApproved").textContent = data.counts.approved ?? 0;
      $("mPublished").textContent = data.counts.published ?? 0;
      $("mRejected").textContent = data.counts.rejected ?? 0;
      $("runHint").textContent =
        `${data.inbox_count} PDF(s) in inbox · ${data.sources_count} source(s) in sources.yaml · Exports to ${data.export_dir}`;

      renderRunState(data.run);
      if (data.run.running && !state.pollTimer) {
        startPolling();
      }
    }

    function startPolling() {
      stopPolling();
      state.pollTimer = setInterval(async () => {
        try {
          const run = await apiFetch("/api/run/status");
          renderRunState(run);
          if (!run.running) {
            stopPolling();
            await Promise.all([loadStatus(), loadDrafts()]);
            if (run.summary) {
              showToast(
                `Done: ${run.summary.processed} processed, ${run.summary.skipped} skipped, ${run.summary.failed} failed`
              );
            } else if (run.error) {
              showToast(`Parser failed: ${run.error}`, true);
            }
          }
        } catch (_) {
          stopPolling();
        }
      }, 1000);
    }

    function stopPolling() {
      if (state.pollTimer) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
      }
    }

    function renderDraftsTable() {
      const q = $("searchInput").value.trim().toLowerCase();
      const filtered = state.drafts.filter((d) => {
        if (!q) return true;
        return (
          (d.exam_name || "").toLowerCase().includes(q) ||
          (d.organization || "").toLowerCase().includes(q) ||
          (d.advertisement_number || "").toLowerCase().includes(q) ||
          String(d.id) === q
        );
      });

      const body = $("draftsBody");
      if (filtered.length === 0) {
        body.innerHTML =
          `<tr><td colspan="6" class="muted" style="text-align:center; padding: 24px;">No drafts found.</td></tr>`;
        return;
      }

      body.innerHTML = filtered
        .map((d) => {
          const selected = d.id === state.selectedId ? "selected" : "";
          const dateRange = [d.start_date, d.last_date].filter(Boolean).join(" → ") || "—";
          return `
            <tr data-id="${d.id}" class="${selected}">
              <td><strong>#${d.id}</strong></td>
              <td>
                <div style="font-weight:600;">${escapeHtml(d.exam_name)}</div>
                <div class="muted">${escapeHtml(d.organization || "Unknown org")}${d.advertisement_number ? ` · Advt ${escapeHtml(d.advertisement_number)}` : ""}</div>
              </td>
              <td style="white-space:nowrap; font-size:12px;">${escapeHtml(dateRange)}</td>
              <td>${d.posts_count}</td>
              <td>${Number(d.confidence).toFixed(2)}</td>
              <td><span class="badge ${escapeHtml(d.status)}">${escapeHtml(d.status)}</span></td>
            </tr>
          `;
        })
        .join("");

      body.querySelectorAll("tr[data-id]").forEach((row) => {
        row.addEventListener("click", () => selectDraft(Number(row.dataset.id)));
      });
    }

    async function loadDrafts() {
      const data = await apiFetch(`/api/drafts?status=${encodeURIComponent(state.statusFilter)}`);
      state.drafts = data.drafts || [];
      renderDraftsTable();
    }

    async function selectDraft(id) {
      state.selectedId = id;
      renderDraftsTable();
      const panel = $("detailPanel");
      panel.innerHTML = `<div class="detail-empty">Loading draft #${id}...</div>`;

      try {
        const d = await apiFetch(`/api/drafts/${id}`);
        const srcHref = safeUrl(d.source_url);
        const applyHref = safeUrl(d.apply_url);
        const truncationNotice = d.truncation_pages?.length
          ? `<div class="warning"><strong>Unprocessed PDF pages:</strong> ${escapeHtml(d.truncation_pages.join(", "))}. Publishing stays blocked until you review and acknowledge them.</div>`
          : "";
        const truncationAck = d.truncation_pages?.length && !d.truncation_acknowledged
          ? `<button type="button" class="warning small" id="ackTruncationBtn">I reviewed these omitted pages</button>`
          : "";

        const postsHtml =
          d.posts && d.posts.length
            ? `<table style="margin-top:6px;">
                <thead><tr><th>Post</th><th>Category</th><th>Count</th></tr></thead>
                <tbody>
                  ${d.posts
                    .map(
                      (p) => `<tr>
                        <td>${escapeHtml(p.post_name || "—")}</td>
                        <td>${escapeHtml(p.category || "—")}</td>
                        <td>${p.count ?? "—"}</td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table>`
            : `<div class="muted">No posts extracted.</div>`;

        panel.innerHTML = `
          <div style="display:flex; align-items:flex-start; justify-content:space-between; gap:10px;">
            <div>
              <div class="muted">Draft #${d.id} · Hash ${escapeHtml(d.pdf_hash)}</div>
              <h3 style="margin:2px 0 0; font-size:16px;">${escapeHtml(d.exam_name)}</h3>
            </div>
            <span class="badge ${escapeHtml(d.status)}">${escapeHtml(d.status)}</span>
          </div>

          <dl class="detail-meta">
            <dt>Organization</dt><dd>${escapeHtml(d.organization || "—")}</dd>
            <dt>Advt. No.</dt><dd>${escapeHtml(d.advertisement_number || "—")}</dd>
            <dt>Start Date</dt><dd>${escapeHtml(d.start_date || "—")}</dd>
            <dt>Last Date</dt><dd>${escapeHtml(d.last_date || "—")}</dd>
            <dt>Confidence</dt><dd>${Number(d.confidence).toFixed(2)}</dd>
            <dt>Source PDF</dt><dd>${srcHref ? `<a href="${escapeHtml(srcHref)}" target="_blank" rel="noopener noreferrer">${escapeHtml(srcHref)}</a>` : "—"}</dd>
            <dt>Apply URL</dt><dd>${applyHref ? `<a href="${escapeHtml(applyHref)}" target="_blank" rel="noopener noreferrer">${escapeHtml(applyHref)}</a>` : escapeHtml(d.apply_url || "—")}</dd>
          </dl>

          ${truncationNotice}
          ${d.warnings?.length ? `<ul class="warning-list">${d.warnings.map((warning) => `<li>${escapeHtml(warning)}</li>`).join("")}</ul>` : ""}

          <div class="actions">
            <button type="button" class="success small" id="approveBtn">Approve</button>
            <button type="button" class="danger small" id="rejectBtn">Reject</button>
            <button type="button" class="small" id="pendingBtn">Set Pending</button>
            <button type="button" class="primary small" id="exportBtn">Export YAML</button>
            ${truncationAck}
            <label class="checkbox-field" style="height:30px; font-size:12px;">
              <input type="checkbox" id="forceExportCheck" />
              Force
            </label>
          </div>

          <div style="margin-bottom:14px;">
            <strong style="font-size:12px; color:var(--text-muted);">EXTRACTED POSTS</strong>
            ${postsHtml}
          </div>

          <div>
            <div style="display:flex; align-items:center; justify-content:space-between;">
              <strong style="font-size:12px; color:var(--text-muted);">YAML PREVIEW</strong>
              <button type="button" class="small" id="copyYamlBtn">Copy YAML</button>
            </div>
            <pre class="code" id="yamlPreview">${escapeHtml(d.yaml_preview)}</pre>
          </div>

          <details style="margin-top:12px;">
            <summary class="muted" style="cursor:pointer; font-weight:600;">Raw extraction JSON</summary>
            <pre class="code">${escapeHtml(JSON.stringify(d.raw_extraction, null, 2))}</pre>
          </details>
        `;

        $("approveBtn").addEventListener("click", () => updateDraftStatus(d.id, "approved"));
        $("rejectBtn").addEventListener("click", () => updateDraftStatus(d.id, "rejected"));
        $("pendingBtn").addEventListener("click", () => updateDraftStatus(d.id, "pending"));
        $("exportBtn").addEventListener("click", () => exportDraft(d.id));
        if ($("ackTruncationBtn")) {
          $("ackTruncationBtn").addEventListener("click", () => acknowledgeTruncation(d.id));
        }
        $("copyYamlBtn").addEventListener("click", async () => {
          await navigator.clipboard.writeText(d.yaml_preview);
          showToast("YAML copied to clipboard");
        });
      } catch (err) {
        panel.innerHTML = `<div class="detail-empty">${escapeHtml(err.message)}</div>`;
      }
    }

    async function updateDraftStatus(id, status) {
      try {
        await apiFetch(`/api/drafts/${id}/status`, {
          method: "POST",
          body: JSON.stringify({ status }),
        });
        showToast(`Draft #${id} marked as ${status}`);
        await Promise.all([loadStatus(), loadDrafts(), selectDraft(id)]);
      } catch (err) {
        showToast(err.message, true);
      }
    }

    async function exportDraft(id) {
      const force = $("forceExportCheck")?.checked || false;
      try {
        if (force) showToast("WARNING: force skips approval state only; all publish checks still run.", true);
        const res = await apiFetch(`/api/drafts/${id}/export`, {
          method: "POST",
          body: JSON.stringify({ force }),
        });
        showToast(`Exported to ${res.out_path}`);
        await Promise.all([loadStatus(), loadDrafts(), selectDraft(id)]);
      } catch (err) {
        showToast(err.message, true);
      }
    }

    async function acknowledgeTruncation(id) {
      if (!window.confirm("Confirm that you inspected the listed pages omitted from model processing.")) return;
      try {
        await apiFetch(`/api/drafts/${id}/ack-truncation`, {
          method: "POST",
          body: JSON.stringify({ acknowledged: true }),
        });
        showToast("Omitted-page review acknowledged");
        await selectDraft(id);
      } catch (err) {
        showToast(err.message, true);
      }
    }

    $("modeSelect").addEventListener("change", (e) => {
      $("localDirField").classList.toggle("hidden", e.target.value !== "local");
    });

    $("runForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const mode = $("modeSelect").value;
      const limit = Number($("limitInput").value || 0);
      const pdf_dir = $("localDirInput").value.trim();
      const reprocess = $("reprocessCheck").checked;
      try {
        const res = await apiFetch("/api/run", {
          method: "POST",
          body: JSON.stringify({ mode, limit, pdf_dir, reprocess }),
        });
        renderRunState(res.run);
        startPolling();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    function updateApiKeyStatusText() {
      const selected = $("keyNameSelect").value;
      const info = (state.apiKeys || {})[selected];
      const text = info && info.configured
        ? `${selected} is currently set (${info.hint || "••••"}). Saving updates parser/.env immediately.`
        : `${selected} is not set yet. Saving writes to parser/.env and applies immediately.`;
      $("apiKeyStatusText").textContent = text;
    }

    $("keyPill").addEventListener("click", () => {
      const card = $("apiKeyCard");
      card.classList.toggle("hidden");
      if (!card.classList.contains("hidden")) {
        updateApiKeyStatusText();
        $("apiKeyInput").focus();
      }
    });

    $("closeApiKeyBtn").addEventListener("click", () => {
      $("apiKeyCard").classList.add("hidden");
      $("apiKeyInput").value = "";
    });

    $("keyNameSelect").addEventListener("change", updateApiKeyStatusText);

    $("showKeyCheck").addEventListener("change", (e) => {
      $("apiKeyInput").type = e.target.checked ? "text" : "password";
    });

    $("apiKeyForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const key_name = $("keyNameSelect").value;
      const api_key = $("apiKeyInput").value.trim();
      if (!api_key) {
        showToast("Please paste an API key first.", true);
        return;
      }
      const btn = $("saveApiKeyBtn");
      btn.disabled = true;
      try {
        const res = await apiFetch("/api/settings/api-key", {
          method: "POST",
          body: JSON.stringify({ key_name, api_key }),
        });
        $("apiKeyInput").value = "";
        $("apiKeyCard").classList.add("hidden");
        showToast(`Saved ${res.key_name} (${res.hint})`);
        await loadStatus();
      } catch (err) {
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });

    $("refreshBtn").addEventListener("click", async () => {
      await Promise.all([loadStatus(), loadDrafts()]);
      showToast("Refreshed");
    });

    $("searchInput").addEventListener("input", renderDraftsTable);

    document.querySelectorAll(".tab[data-status]").forEach((tab) => {
      tab.addEventListener("click", async () => {
        document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        state.statusFilter = tab.dataset.status;
        await loadDrafts();
      });
    });

    Promise.all([loadStatus(), loadDrafts()]).catch((err) => {
      showToast(err.message, true);
    });
  </script>
</body>
</html>
"""
