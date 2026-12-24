# Sarkari Saaf Parser

Lean, token-efficient AI extraction pipeline for official recruitment PDFs.

```
FETCH (sources.yaml / inbox) → EXTRACT (pypdf + PyMuPDF/Tesseract OCR) → CLEAN (regex) → CHUNK → LLM (Gemini / Nemotron) → DRAFT (SQLite)
```

## Setup

```bash
cd parser
uv sync
cp config.yaml.example config.yaml   # if creating a fresh config
```

Set your API key in `parser/.env`:

```env
GEMINI_API_KEY=your-key-here
# Optional overrides:
# GEMINI_MODEL=gemini-3.5-flash-lite
# GEMINI_CALL_DELAY=1.0
```

> **Note:** Tesseract OCR (`eng` + `hin`) is used automatically on sparse/scanned pages (`< 100` extracted chars). Page rendering uses PyMuPDF, so Poppler (`pdftoppm`) is not required.

For optional NVIDIA Nemotron support:

```bash
uv sync --extra nemotron
```

Then set `use_nemotron: true` in `config.yaml` and add `NVIDIA_API_KEY` to `parser/.env`.

## Usage

```bash
# Fetch new PDFs from sources.yaml and create drafts
uv run parse run --limit 10

# Or process PDFs already downloaded in parser/inbox/ (e.g. via scripts/parse-hp-sources.mjs)
uv run parse run --inbox --limit 10

# List pending drafts (or --status all|approved|rejected|published)
uv run parse list

# Inspect a draft's full JSON and YAML preview
uv run parse show 1

# Approve or reject
uv run parse approve 1
uv run parse reject 2

# Export an approved draft to src/content/jobs/
uv run parse export 1 --out ../src/content/jobs
```

## Token Optimizations

- Skips OCR when `pypdf` extracts `>= 100` chars on a page.
- Downscales rendered OCR images to `max_image_dimension: 1600`.
- Strips repeated headers/footers across pages (`>= 50%` frequency), page numbers, and non-Latin/Devanagari noise before chunking.
- Single structured JSON call per chunk (not per field).
- Caches raw extraction JSON in `data/cache/` and deduplicates drafts by PDF SHA-256 hash.

## Tests

```bash
uv run pytest
```
