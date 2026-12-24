"""Fetch official recruitment PDFs and load local PDFs with sidecar metadata."""

from __future__ import annotations

import asyncio
import hashlib
import json
import ssl
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from parser.config import is_allowed_url


@dataclass
class FetchedPDF:
    path: Path
    pdf_hash: str
    source_url: str = ""
    organization: str | None = None
    listing_url: str = ""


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
        }
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return FetchedPDF(
        path=pdf_path,
        pdf_hash=pdf_hash,
        source_url=source_url,
        organization=source_name or None,
        listing_url=listing_url,
    )


def list_local_pdfs(pdf_dir: Path) -> list[FetchedPDF]:
    """List PDFs in a local directory, reading optional .meta.json sidecars."""
    if not pdf_dir.exists():
        return []
    results: list[FetchedPDF] = []
    for pdf_path in sorted(pdf_dir.glob("*.pdf")):
        meta_path = pdf_path.with_suffix(".meta.json")
        source_url = ""
        organization: str | None = None
        listing_url = ""
        pdf_hash = ""
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                pdf_hash = str(meta.get("sha256") or "")
                source_url = str(meta.get("source_url") or "")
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
                follow_redirects=True,
                verify=verify,
            ) as client:
                resp = await client.get(listing_url)
                resp.raise_for_status()
                pdf_urls = _extract_pdf_links(resp.text, str(resp.url), allowed_domains)

                fetched_count = 0
                for pdf_url in pdf_urls:
                    if fetched_count >= max_per_source:
                        break
                    if delay > 0:
                        await asyncio.sleep(delay)
                    try:
                        pdf_resp = await client.get(pdf_url)
                        pdf_resp.raise_for_status()
                        content = pdf_resp.content
                        if not content.startswith(b"%PDF"):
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
                        )
                        downloaded.append(item)
                        fetched_count += 1
                    except httpx.HTTPError:
                        continue
        except httpx.HTTPError:
            continue

    return downloaded
