"""Fetch official recruitment PDFs and load local PDFs with sidecar metadata."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import socket
import ssl
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from parser.config import is_allowed_url

logger = logging.getLogger(__name__)


@dataclass
class FetchedPDF:
    path: Path
    pdf_hash: str
    source_url: str = ""
    organization: str | None = None
    listing_url: str = ""
    final_url: str = ""


def _validate_target(url: str, allowed_domains: dict[str, Any]) -> tuple[str, int, str]:
    """Reject unsafe schemes, disallowed hosts, and non-public DNS answers.

    Returns ``(hostname, port, pinned_ip)`` so callers connect directly to a
    validated public IP and avoid a second DNS lookup (DNS-rebinding TOCTOU).
    """
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Fetch target must be an allowlisted HTTPS URL without user info.")
    if not is_allowed_url(url, allowed_domains):
        raise ValueError("Fetch target is outside the production allowlist.")
    try:
        port = parsed.port or 443
        addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError) as exc:
        raise ValueError("Fetch target DNS lookup failed.") from exc
    if not addresses:
        raise ValueError("Fetch target has no DNS addresses.")
    pinned_ip: str | None = None
    for record in addresses:
        ip = ipaddress.ip_address(record[4][0].split("%", 1)[0])
        if not ip.is_global:
            raise ValueError("Fetch target resolves to a non-public IP address.")
        if pinned_ip is None:
            pinned_ip = str(ip)
    assert pinned_ip is not None
    return parsed.hostname, port, pinned_ip


def _build_pinned_request(url: str, hostname: str, port: int, pinned_ip: str) -> tuple[str, str]:
    """Rewrite an HTTPS URL to connect to a validated IP while preserving Host/SNI."""
    parsed = urlparse(url)
    ip_host = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    port_suffix = "" if port == 443 else f":{port}"
    path = parsed.path or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    host_header = hostname if port == 443 else f"{hostname}:{port}"
    return f"https://{ip_host}{port_suffix}{path}{query}", host_header


def is_pdf_bytes(content: bytes) -> bool:
    """Require the canonical PDF header marker, independent of URL extension or MIME type."""
    return content.startswith(b"%PDF-")


async def _get_bounded(
    client: httpx.AsyncClient,
    url: str,
    allowed_domains: dict[str, Any],
    *,
    max_bytes: int,
    max_redirects: int,
) -> tuple[str, bytes, str]:
    current = url
    for _ in range(max_redirects + 1):
        hostname, port, pinned_ip = _validate_target(current, allowed_domains)
        pinned_url, host_header = _build_pinned_request(current, hostname, port, pinned_ip)
        async with client.stream(
            "GET",
            pinned_url,
            follow_redirects=False,
            headers={"Host": host_header},
            extensions={"sni_hostname": hostname},
        ) as response:
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("Redirect response is missing Location.")
                current = urljoin(current, location)
                continue
            response.raise_for_status()
            content_length = response.headers.get("content-length")
            if content_length and int(content_length) > max_bytes:
                raise ValueError("Download exceeds configured byte limit.")
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError("Download exceeds configured byte limit.")
                chunks.append(chunk)
            return current, b"".join(chunks), response.headers.get("content-type", "")
    raise ValueError("Too many redirects.")


class _PdfLinkParser(HTMLParser):
    """Lightweight HTML link extractor for PDF anchors."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        for key, value in attrs:
            if key.lower() == "href" and value:
                self.hrefs.append(value.strip())


def _extract_pdf_links(html: str, base_url: str, allowed_domains: dict[str, list[str]]) -> list[str]:
    parser = _PdfLinkParser()
    parser.feed(html)
    seen: set[str] = set()
    urls: list[str] = []
    for href in parser.hrefs:
        if href.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = urljoin(base_url, href)
        path_lower = urlparse(absolute).path.lower()
        if not path_lower.endswith(".pdf"):
            continue
        if not is_allowed_url(absolute, allowed_domains):
            continue
        if absolute not in seen:
            seen.add(absolute)
            urls.append(absolute)
    return urls


def _build_ssl_context(allow_legacy_tls: bool) -> ssl.SSLContext | bool:
    if not allow_legacy_tls:
        return True
    ctx = ssl.create_default_context()
    if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
        ctx.options |= ssl.OP_LEGACY_SERVER_CONNECT
    return ctx


def _save_pdf_with_meta(
    pdf_dir: Path,
    content: bytes,
    source_url: str,
    listing_url: str,
    source_name: str,
    final_url: str = "",
) -> FetchedPDF:
    pdf_hash = hashlib.sha256(content).hexdigest()
    pdf_path = pdf_dir / f"{pdf_hash}.pdf"
    meta_path = pdf_dir / f"{pdf_hash}.meta.json"
    if not pdf_path.exists():
        pdf_path.write_bytes(content)
    if not meta_path.exists():
        meta = {
            "sha256": pdf_hash,
            "source_url": source_url,
            "listing": listing_url,
            "source_name": source_name,
            "final_url": final_url or source_url,
        }
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return FetchedPDF(
        path=pdf_path,
        pdf_hash=pdf_hash,
        source_url=source_url,
        organization=source_name or None,
        listing_url=listing_url,
        final_url=final_url or source_url,
    )


def list_local_pdfs(pdf_dir: Path) -> list[FetchedPDF]:
    """List PDFs in a local directory, reading optional .meta.json sidecars."""
    if not pdf_dir.exists():
        return []
    results: list[FetchedPDF] = []
    for pdf_path in sorted(pdf_dir.glob("*.pdf")):
        meta_path = pdf_path.with_suffix(".meta.json")
        source_url = ""
        final_url = ""
        organization: str | None = None
        listing_url = ""
        pdf_hash = ""
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                pdf_hash = str(meta.get("sha256") or "")
                source_url = str(meta.get("source_url") or "")
                final_url = str(meta.get("final_url") or source_url)
                listing_url = str(meta.get("listing") or "")
                organization = meta.get("source_name") or None
            except (json.JSONDecodeError, OSError):
                pass
        if not pdf_hash:
            pdf_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        results.append(
            FetchedPDF(
                path=pdf_path,
                pdf_hash=pdf_hash,
                source_url=source_url,
                organization=organization,
                listing_url=listing_url,
                final_url=final_url,
            )
        )
    return results


async def fetch_new_pdfs(
    sources: list[dict[str, Any]],
    pdf_dir: Path,
    allowed_domains: dict[str, list[str]],
    fetch_config: dict[str, Any],
) -> list[FetchedPDF]:
    """Download new PDFs from official source listing pages (deduplicated by SHA-256)."""
    pdf_dir.mkdir(parents=True, exist_ok=True)
    timeout = float(fetch_config.get("timeout_seconds", 30))
    user_agent = str(fetch_config.get("user_agent", "Mozilla/5.0 (compatible; SarkariSaaf/1.0)"))
    delay = float(fetch_config.get("delay_between_requests", 2.0))
    max_per_source = int(fetch_config.get("max_pdfs_per_source", 10))

    existing_hashes = {p.stem for p in pdf_dir.glob("*.pdf") if len(p.stem) == 64}
    downloaded: list[FetchedPDF] = []

    for source in sources:
        listing_url = str(source["url"])
        source_name = str(source.get("organization") or source.get("name") or "")
        allow_legacy_tls = bool(source.get("allowLegacyTls", False))
        headers = {"User-Agent": user_agent}
        if source.get("referer"):
            headers["Referer"] = str(source["referer"])

        verify = _build_ssl_context(allow_legacy_tls)
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                headers=headers,
                follow_redirects=False,
                verify=verify,
            ) as client:
                final_listing_url, listing_bytes, _ = await _get_bounded(
                    client,
                    listing_url,
                    allowed_domains,
                    max_bytes=int(fetch_config.get("max_listing_bytes", 3_000_000)),
                    max_redirects=int(fetch_config.get("max_redirects", 5)),
                )
                pdf_urls = _extract_pdf_links(listing_bytes.decode("utf-8", errors="replace"), final_listing_url, allowed_domains)

                fetched_count = 0
                for pdf_url in pdf_urls:
                    if fetched_count >= max_per_source:
                        break
                    if delay > 0:
                        await asyncio.sleep(delay)
                    try:
                        final_pdf_url, content, _ = await _get_bounded(
                            client,
                            pdf_url,
                            allowed_domains,
                            max_bytes=int(fetch_config.get("max_download_bytes", 25_000_000)),
                            max_redirects=int(fetch_config.get("max_redirects", 5)),
                        )
                        if not is_pdf_bytes(content):
                            continue
                        pdf_hash = hashlib.sha256(content).hexdigest()
                        if pdf_hash in existing_hashes:
                            continue
                        existing_hashes.add(pdf_hash)
                        item = _save_pdf_with_meta(
                            pdf_dir=pdf_dir,
                            content=content,
                            source_url=pdf_url,
                            listing_url=listing_url,
                            source_name=source_name,
                            final_url=final_pdf_url,
                        )
                        downloaded.append(item)
                        fetched_count += 1
                    except (httpx.HTTPError, ValueError, OSError) as exc:
                        logger.warning("Skipping PDF %s (%s: %s)", pdf_url, type(exc).__name__, exc)
                        continue
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.warning("Skipping listing %s (%s: %s)", listing_url, type(exc).__name__, exc)
            continue

    return downloaded
