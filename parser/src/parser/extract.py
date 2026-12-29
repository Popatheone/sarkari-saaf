"""Extract text from PDFs with pypdf and OCR sparse pages via PyMuPDF + Tesseract."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pypdf import PdfReader

logger = logging.getLogger(__name__)


def _ocr_page_with_pymupdf(
    pdf_path: Path,
    page_index: int,
    dpi: int,
    max_image_dimension: int,
    languages: list[str],
) -> str:
    """Render a single PDF page with PyMuPDF (no Poppler needed) and run Tesseract OCR."""
    import pymupdf
    import pytesseract
    from PIL import Image

    lang = "+".join(languages) if languages else "eng+hin"
    safe_dpi = min(max(72, dpi), 300)
    safe_dimension = min(max(256, max_image_dimension), 3000)

    with pymupdf.open(pdf_path) as doc:
        page = doc.load_page(page_index)
        page_extent = max(page.rect.width, page.rect.height, 1.0)
        scale = min(safe_dpi / 72.0, safe_dimension / page_extent)
        matrix = pymupdf.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    if max(img.size) > max_image_dimension:
        img.thumbnail((max_image_dimension, max_image_dimension))

    return pytesseract.image_to_string(img, lang=lang)


def extract_text_from_pdf(
    pdf_path: Path,
    ocr_config: dict[str, Any] | None = None,
    cache_dir: Path | None = None,
    pdf_hash: str | None = None,
) -> list[dict[str, Any]]:
    """
    Extract text page-by-page using pypdf, falling back to Tesseract OCR on sparse pages.

    Returns list of dicts:
      {"page": 1, "text": "...", "images_ocr": ["..."], "source": "pypdf|tesseract"}
    """
    cfg = ocr_config or {}
    ocr_enabled = bool(cfg.get("enabled", True))
    languages = list(cfg.get("languages", ["eng", "hin"]))
    dpi = int(cfg.get("dpi", 200))
    max_dim = int(cfg.get("max_image_dimension", 1600))
    min_text_chars = int(cfg.get("min_text_chars", 100))
    max_pages = min(max(1, int(cfg.get("max_pages", 25))), 100)
    max_ocr_pages = min(max(0, int(cfg.get("max_ocr_pages", 10))), max_pages)

    cache_file = (cache_dir / f"{pdf_hash}.extract.json") if (cache_dir and pdf_hash) else None
    if cache_file and cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            return cached[:max_pages]
        except (json.JSONDecodeError, OSError):
            pass

    reader = PdfReader(str(pdf_path))
    pages_to_read = reader.pages[:max_pages]
    results: list[dict[str, Any]] = []
    ocr_count = 0

    for idx, page in enumerate(pages_to_read):
        page_num = idx + 1
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001
            logger.warning("pypdf failed on %s page %d: %s", pdf_path.name, page_num, exc)
            text = ""

        images_ocr: list[str] = []
        if ocr_enabled and len(text.strip()) < min_text_chars and ocr_count < max_ocr_pages:
            try:
                ocr_text = _ocr_page_with_pymupdf(
                    pdf_path=pdf_path,
                    page_index=idx,
                    dpi=dpi,
                    max_image_dimension=max_dim,
                    languages=languages,
                )
                ocr_count += 1
                if ocr_text.strip():
                    images_ocr.append(ocr_text)
            except Exception as exc:  # noqa: BLE001
                logger.warning("OCR failed on %s page %d: %s", pdf_path.name, page_num, exc)

        results.append(
            {
                "page": page_num,
                "text": text,
                "images_ocr": images_ocr,
                "source": "tesseract" if images_ocr else "pypdf",
            }
        )

    if cache_file:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")

    return results


def get_pdf_page_count(pdf_path: Path) -> int:
    """Return a PDF page count for truncation reporting without rendering pages."""
    return len(PdfReader(str(pdf_path)).pages)
