# Parser Rewrite Plan: Clean AI-Assisted Extraction Pipeline

## Goal
Replace the current over-engineered `parser/` folder with a **lean, token-efficient pipeline** that:
1. Fetches new PDFs from official HP sources
2. Extracts text (pypdf) + OCR images (Tesseract)
3. Cleans text aggressively to minimize tokens
4. Sends only relevant chunks to Gemini for structured extraction
5. Stores drafts in a simple "Drafts" table for 1-click review/approval

---

## Architecture Overview

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  FETCH      │────▶│  EXTRACT    │────▶│  CLEAN      │────▶│  EXTRACT    │────▶│  DRAFT      │
│  (sources)  │     │  (pdf+ocr)  │     │  (regex)    │     │  (Gemini)   │     │  (SQLite)   │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
       │                   │                   │                   │                   │
  hp-sources.yaml    pypdf + Tesseract   strip headers/    structured JSON    exam_name,
  12 HP gov URLs     (eng+hin)           footers, pagenums   exam_name,        start_date,
                                         non-Eng/Hin        start_date,        last_date,
                                                                       last_date,       status
                                                                       + metadata       (pending/
                                                                                       approved/
                                                                                       rejected)
```

---

## Phase 1: Project Structure (New)

```
parser/
├── pyproject.toml              # Minimal deps: pypdf, pytesseract, pdf2image, google-genai, typer, rich, sqlalchemy
├── config.yaml                 # Single config: API keys, model, source URLs, thresholds
├── sources.yaml                # HP source URLs (reuse existing hp-sources.yaml)
├── src/parser/
│   ├── __init__.py
│   ├── config.py               # Load config.yaml
│   ├── fetch.py                # Download PDFs from sources
│   ├── extract.py              # pypdf text + Tesseract OCR on images
│   ├── clean.py                # Regex text cleanup (token optimization)
│   ├── chunk.py                # Smart chunking for LLM context window
│   ├── llm.py                  # Gemini API call with structured output
│   ├── draft.py                # SQLite Drafts table + CRUD
│   ├── pipeline.py             # Orchestrates: fetch → extract → clean → chunk → llm → draft
│   └── cli.py                  # Typer commands: run, status, approve, reject, list
├── data/
│   ├── pdfs/                   # Downloaded PDFs (gitignored)
│   ├── drafts.db               # SQLite database (gitignored)
│   └── cache/                  # Extracted/cleaned text cache (gitignored)
└── tests/
    └── test_pipeline.py        # Integration test with mock PDF
```

---

## Phase 2: Core Modules Specification

### 2.1 `config.yaml` (Single Source of Truth)
```yaml
# parser/config.yaml
gemini:
  api_key_env: "GEMINI_API_KEY"           # Read from env
  model: "gemini-1.5-flash"               # Cheap, fast, 1M context
  temperature: 0
  max_output_tokens: 1024

# Alternative: NVIDIA Nemotron (if preferred)
nemotron:
  api_key_env: "NVIDIA_API_KEY"
  model: "nvidia/nemotron-3.5-decision-8b"
  base_url: "https://integrate.api.nvidia.com/v1"

extraction:
  target_fields: ["exam_name", "start_date", "last_date", "organization", "posts", "apply_url"]
  max_chunk_chars: 8000                   # Fit in context with prompt
  overlap_chars: 500
  min_chunk_chars: 500                    # Skip tiny chunks

ocr:
  enabled: true
  languages: ["eng", "hin"]
  dpi: 200                                # Lower = faster, less tokens
  max_image_dimension: 1600               # Downscale large images

fetch:
  timeout_seconds: 30
  user_agent: "Mozilla/5.0 (compatible; SarkariSaaf/1.0)"
  delay_between_requests: 2.0
  max_pdfs_per_source: 10

cleanup:
  remove_headers_footers: true
  remove_page_numbers: true
  collapse_whitespace: true
  keep_only_eng_hin: true                 # Strip non-Latin/Devanagari
  min_line_length: 3
```

### 2.2 `fetch.py` — Download PDFs from Sources
```python
# src/parser/fetch.py
from pathlib import Path
from typing import List, Dict
import httpx
import hashlib
from parser.config import load_config

async def fetch_new_pdfs(sources: List[Dict], pdf_dir: Path, max_per_source: int) -> List[Path]:
    """
    For each source URL:
    1. GET the listing page
    2. Extract PDF links (href ending in .pdf or content-type=application/pdf)
    3. Filter to allowed domains (reuse shared/allowed-domains.json)
    4. Download new PDFs (by SHA256 hash, skip duplicates)
    5. Return list of saved PDF paths
    """
    # Reuse logic from scripts/parse-hp-sources.mjs but in Python
    # Simple, no browser, no JS rendering — if a source needs JS, skip it
    pass
```

### 2.3 `extract.py` — Text + OCR Extraction
```python
# src/parser/extract.py
from pathlib import Path
from typing import List, Dict
from pypdf import PdfReader
from pdf2image import convert_from_path
import pytesseract

def extract_text_from_pdf(pdf_path: Path) -> List[Dict]:
    """
    Returns: [{"page": 1, "text": "...", "images_ocr": ["..."], "source": "pypdf|tesseract"}]
    """
    reader = PdfReader(pdf_path)
    results = []
    
    for i, page in enumerate(reader.pages, 1):
        # 1. Try pypdf text extraction first
        text = page.extract_text() or ""
        
        # 2. If text is sparse (< 100 chars), OCR the page image
        images_ocr = []
        if len(text.strip()) < 100:
            images = convert_from_path(pdf_path, dpi=200, first_page=i, last_page=i)
            for img in images:
                # Downscale if needed
                if max(img.size) > 1600:
                    img.thumbnail((1600, 1600))
                ocr_text = pytesseract.image_to_string(img, lang="eng+hin")
                images_ocr.append(ocr_text)
        
        results.append({
            "page": i,
            "text": text,
            "images_ocr": images_ocr,
            "source": "tesseract" if images_ocr else "pypdf"
        })
    
    return results
```

### 2.4 `clean.py` — Aggressive Token Optimization
```python
# src/parser/clean.py
import re
from typing import List, Dict

def clean_extracted_pages(pages: List[Dict]) -> List[Dict]:
    """
    Apply cleanup to each page's text + OCR text.
    Returns same structure with 'cleaned_text' added.
    """
    cleaned_pages = []
    
    for page in pages:
        # Combine pypdf text + OCR text
        full_text = page["text"] + "\n" + "\n".join(page["images_ocr"])
        
        # 1. Remove repeated headers/footers (lines that appear on >50% of pages)
        #    → Done in second pass after collecting all pages
        
        # 2. Remove page numbers (standalone numbers, "Page X of Y", "X / Y")
        full_text = re.sub(r'^\s*\d+\s*$', '', full_text, flags=re.MULTILINE)
        full_text = re.sub(r'(?i)page\s+\d+\s*(?:of|/)\s*\d+', '', full_text)
        
        # 3. Collapse whitespace
        full_text = re.sub(r'\s+', ' ', full_text)
        
        # 4. Keep only English (Latin) + Hindi (Devanagari) + digits + basic punctuation
        #    Unicode ranges: Latin (\u0000-\u007F), Devanagari (\u0900-\u097F)
        full_text = re.sub(r'[^\u0000-\u007F\u0900-\u097F\s.,;:()\-\'\"/₹%@]', ' ', full_text)
        
        # 5. Remove lines that are too short (noise)
        lines = [ln.strip() for ln in full_text.split('\n') if len(ln.strip()) >= 3]
        full_text = '\n'.join(lines)
        
        cleaned_pages.append({**page, "cleaned_text": full_text.strip()})
    
    # 6. Second pass: detect and remove repeated headers/footers
    if len(cleaned_pages) > 2:
        line_counts = {}
        for p in cleaned_pages:
            for line in p["cleaned_text"].split('\n'):
                line_counts[line] = line_counts.get(line, 0) + 1
        
        threshold = len(cleaned_pages) * 0.5
        repeated = {ln for ln, cnt in line_counts.items() if cnt >= threshold}
        
        for p in cleaned_pages:
            p["cleaned_text"] = '\n'.join(
                ln for ln in p["cleaned_text"].split('\n') if ln not in repeated
            )
    
    return cleaned_pages
```

### 2.5 `chunk.py` — Smart Chunking for LLM
```python
# src/parser/chunk.py
from typing import List, Dict

def chunk_pages(pages: List[Dict], max_chars: int = 8000, overlap: int = 500) -> List[Dict]:
    """
    Combine cleaned pages into chunks that fit LLM context.
    Each chunk knows which pages it came from for citations.
    """
    chunks = []
    current_chunk = ""
    current_pages = []
    
    for page in pages:
        text = page["cleaned_text"]
        if not text:
            continue
        
        # If adding this page exceeds limit, save current chunk
        if len(current_chunk) + len(text) > max_chars and current_chunk:
            chunks.append({
                "text": current_chunk,
                "pages": current_pages.copy(),
                "char_count": len(current_chunk)
            })
            # Start new chunk with overlap
            overlap_text = current_chunk[-overlap:] if len(current_chunk) > overlap else current_chunk
            current_chunk = overlap_text + "\n\n" + text
            current_pages = [p for p in current_pages if p in page["page"]] + [page["page"]]
        else:
            sep = "\n\n" if current_chunk else ""
            current_chunk += sep + text
            current_pages.append(page["page"])
    
    if current_chunk:
        chunks.append({
            "text": current_chunk,
            "pages": current_pages,
            "char_count": len(current_chunk)
        })
    
    return chunks
```

### 2.6 `llm.py` — Structured Gemini Extraction
```python
# src/parser/llm.py
from typing import Dict, List, Optional
from pydantic import BaseModel, Field
from google import genai
import os
import json

class ExtractedFields(BaseModel):
    exam_name: Optional[str] = Field(None, description="Name of the exam/recruitment")
    organization: Optional[str] = Field(None, description="Issuing organization")
    start_date: Optional[str] = Field(None, description="Application start date (DD MMM YYYY)")
    last_date: Optional[str] = Field(None, description="Application last date (DD MMM YYYY)")
    posts: Optional[List[Dict]] = Field(None, description="List of posts with category and count")
    apply_url: Optional[str] = Field(None, description="Direct application/notification URL")
    advertisement_number: Optional[str] = Field(None, description="Advertisement/Notification number")
    confidence: float = Field(..., ge=0, le=1, description="Extraction confidence 0-1")

SYSTEM_PROMPT = """You are an expert at extracting structured data from Indian government recruitment notifications.
Extract ONLY the fields listed. Return null for missing info. Never guess.
Dates must be in the exact format as written in the document (e.g., "15 March 2027", "15.03.2027").
Return valid JSON only."""

def extract_with_gemini(chunks: List[Dict], config: Dict) -> List[ExtractedFields]:
    client = genai.Client(api_key=os.environ[config["gemini"]["api_key_env"]])
    model = config["gemini"]["model"]
    
    results = []
    for chunk in chunks:
        prompt = f"""{SYSTEM_PROMPT}

Document chunk (pages {chunk['pages']}):
{chunk['text']}

Extract the following fields as JSON:
- exam_name
- organization  
- start_date
- last_date
- posts (array of {{post_name, category, count}})
- apply_url
- advertisement_number
- confidence (0-1)
"""
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config={
                "temperature": config["gemini"]["temperature"],
                "max_output_tokens": config["gemini"]["max_output_tokens"],
                "response_mime_type": "application/json",
            }
        )
        results.append(ExtractedFields.model_validate_json(response.text))
    
    return results
```

### 2.7 `draft.py` — SQLite Drafts Table
```python
# src/parser/draft.py
from sqlalchemy import create_engine, Column, String, Text, DateTime, Enum, Integer
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime
from enum import Enum as PyEnum
from typing import List, Optional
import json

Base = declarative_base()

class DraftStatus(PyEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    PUBLISHED = "published"

class Draft(Base):
    __tablename__ = "drafts"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    pdf_hash = Column(String(64), unique=True, index=True)  # SHA256
    source_url = Column(String(500))
    exam_name = Column(String(200))
    organization = Column(String(200))
    start_date = Column(String(50))
    last_date = Column(String(50))
    posts_json = Column(Text)           # JSON array
    apply_url = Column(String(500))
    advertisement_number = Column(String(100))
    raw_extraction_json = Column(Text)  # Full LLM output for audit
    confidence = Column(String(20))
    status = Column(Enum(DraftStatus), default=DraftStatus.PENDING)
    created_at = Column(DateTime, default=datetime.utcnow)
    reviewed_at = Column(DateTime, nullable=True)
    published_at = Column(DateTime, nullable=True)

# CRUD functions
def init_db(db_path: Path):
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)

def upsert_draft(session, pdf_hash: str, extraction: dict, source_url: str) -> Draft:
    # Merge multiple chunk extractions → take highest confidence non-null values
    merged = merge_extractions(extraction)
    draft = session.query(Draft).filter_by(pdf_hash=pdf_hash).first()
    if not draft:
        draft = Draft(pdf_hash=pdf_hash, source_url=source_url)
    # Update fields...
    session.add(draft)
    session.commit()
    return draft

def list_drafts(session, status: DraftStatus = None) -> List[Draft]:
    q = session.query(Draft)
    if status:
        q = q.filter_by(status=status)
    return q.order_by(Draft.created_at.desc()).all()
```

### 2.8 `pipeline.py` — Orchestrator
```python
# src/parser/pipeline.py
from pathlib import Path
from parser.config import load_config
from parser.fetch import fetch_new_pdfs
from parser.extract import extract_text_from_pdf
from parser.clean import clean_extracted_pages
from parser.chunk import chunk_pages
from parser.llm import extract_with_gemini
from parser.draft import init_db, upsert_draft
import hashlib

async def run_pipeline(config_path: str = "config.yaml", limit: int = 10):
    config = load_config(config_path)
    pdf_dir = Path("data/pdfs")
    pdf_dir.mkdir(parents=True, exist_ok=True)
    
    Session = init_db(Path("data/drafts.db"))
    session = Session()
    
    # 1. Load sources
    sources = load_sources("sources.yaml")  # Reuse hp-sources.yaml
    
    # 2. Fetch new PDFs
    pdf_paths = await fetch_new_pdfs(sources, pdf_dir, config["fetch"]["max_pdfs_per_source"])
    pdf_paths = pdf_paths[:limit]
    
    for pdf_path in pdf_paths:
        pdf_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        
        # Skip if already processed
        if session.query(Draft).filter_by(pdf_hash=pdf_hash).first():
            continue
        
        # 3. Extract text + OCR
        pages = extract_text_from_pdf(pdf_path)
        
        # 4. Clean (token optimization)
        pages = clean_extracted_pages(pages)
        
        # 5. Chunk for LLM
        chunks = chunk_pages(pages, 
                           max_chars=config["extraction"]["max_chunk_chars"],
                           overlap=config["extraction"]["overlap_chars"])
        
        # 6. LLM extraction
        extractions = extract_with_gemini(chunks, config)
        
        # 7. Save draft
        source_url = get_source_url_for_pdf(pdf_path, sources)
        upsert_draft(session, pdf_hash, [e.model_dump() for e in extractions], source_url)
        
        print(f"✓ Draft created: {pdf_path.name}")
    
    session.close()
```

### 2.9 `cli.py` — Simple Commands
```python
# src/parser/cli.py
import typer
from rich.console import Console
from rich.table import Table
from parser.pipeline import run_pipeline
from parser.draft import init_db, list_drafts, DraftStatus
from pathlib import Path

app = typer.Typer(help="Clean recruitment notification parser")
console = Console()

@app.command()
def run(limit: int = typer.Option(10, help="Max PDFs to process")):
    """Fetch new PDFs, extract, and create drafts."""
    import asyncio
    asyncio.run(run_pipeline(limit=limit))

@app.command()
def list(status: str = typer.Option("pending", help="Filter: pending|approved|rejected|all")):
    """List drafts in the review queue."""
    Session = init_db(Path("data/drafts.db"))
    session = Session()
    
    filter_status = None if status == "all" else DraftStatus(status)
    drafts = list_drafts(session, filter_status)
    
    table = Table("ID", "Exam Name", "Org", "Start", "Last", "Confidence", "Status")
    for d in drafts:
        table.add_row(
            str(d.id), d.exam_name or "-", d.organization or "-",
            d.start_date or "-", d.last_date or "-",
            d.confidence or "-", d.status.value
        )
    console.print(table)
    session.close()

@app.command()
def approve(draft_id: int):
    """Approve a draft (move to approved status)."""
    Session = init_db(Path("data/drafts.db"))
    session = Session()
    draft = session.query(Draft).get(draft_id)
    if draft:
        draft.status = DraftStatus.APPROVED
        draft.reviewed_at = datetime.utcnow()
        session.commit()
        console.print(f"[green]Approved draft {draft_id}[/green]")
    session.close()

@app.command()
def reject(draft_id: int):
    """Reject a draft."""
    Session = init_db(Path("data/drafts.db"))
    session = Session()
    draft = session.query(Draft).get(draft_id)
    if draft:
        draft.status = DraftStatus.REJECTED
        draft.reviewed_at = datetime.utcnow()
        session.commit()
        console.print(f"[red]Rejected draft {draft_id}[/red]")
    session.close()

@app.command()
def export(draft_id: int, out_dir: str = "src/content/jobs"):
    """Export approved draft to YAML for website."""
    # Convert draft → website YAML schema
    pass
```

---

## Phase 3: Token Optimization Strategies (Built-In)

| Strategy | Implementation | Estimated Token Savings |
|----------|----------------|------------------------|
| **Image downscaling** | `max_image_dimension: 1600` in config, thumbnail before OCR | 60-80% vs full-res |
| **Skip OCR when pypdf works** | Only OCR pages with < 100 chars extracted text | 70-90% of pages |
| **Header/footer removal** | Detect lines repeated on >50% pages, strip | 15-30% |
| **Page number stripping** | Regex removal | 2-5% |
| **Whitespace collapse** | `re.sub(r'\s+', ' ', text)` | 10-20% |
| **Non-Eng/Hin stripping** | Keep only Latin + Devanagari Unicode ranges | 20-40% on noisy PDFs |
| **Smart chunking** | 8K chars with 500 overlap, skip tiny chunks | Fits context, no waste |
| **Single combined call** | One Gemini call per chunk (not per field) | 10x fewer calls vs old design |

**Estimated cost per PDF**: ~2,000-5,000 input tokens + ~500 output tokens = **~$0.001-0.003 per PDF** on Gemini 1.5 Flash.

---

## Phase 4: Migration from Current Parser

### What to DELETE (entire `parser/` folder)
- All 20+ Python modules (over-engineered: classify, route, verify, match, review UI, eval, watch)
- `prompts/` folder (14 prompt files — replaced by single system prompt)
- `schemas.py` (complex Pydantic with Evidence/Field wrappers — replaced by simple `ExtractedFields`)
- `llm.py` (300+ lines of retry/fallback/cache/schema-stripping — replaced by 30-line simple call)
- `data/work/`, `data/pdfs/`, `drafts/`, `eval/` — all regenerated

### What to KEEP (outside `parser/`)
- `data/sources/hp-sources.yaml` → rename to `parser/sources.yaml`
- `shared/allowed-domains.json` → reused by `fetch.py`
- `shared/job.schema.json` → used by `export` command
- `scripts/parse-hp-sources.mjs` → **keep as fallback/alternative** (zero-cost scraping)

### New `parser/pyproject.toml`
```toml
[project]
name = "sarkari-parser"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "pypdf>=4.0",
    "pdf2image>=1.17",
    "pytesseract>=0.3",
    "google-genai>=1.0",
    "httpx>=0.27",
    "pyyaml>=6.0",
    "sqlalchemy>=2.0",
    "typer>=0.12",
    "rich>=13.7",
    "pydantic>=2.7",
    "python-dotenv>=1.0",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/parser"]

[project.scripts]
parse = "parser.cli:app"
```

---

## Phase 5: Usage Workflow

```bash
# 1. Setup (once)
cd parser
uv sync
cp config.yaml.example config.yaml
# Edit config.yaml: add GEMINI_API_KEY to .env

# 2. Run pipeline (fetches, extracts, creates drafts)
uv run parse run --limit 20

# 3. Review drafts
uv run parse list
# ID  Exam Name                    Org        Start        Last         Confidence  Status
# 1   Assistant Professor Recruit  HPPSC      15 Mar 2027  15 Apr 2027  0.92        pending

# 4. Approve/reject
uv run parse approve 1
uv run parse reject 2

# 5. Export approved to website
uv run parse export 1 --out src/content/jobs

# 6. Validate & deploy
cd ..
npm run validate
git add src/content/jobs/...
git commit -m "Add HPPSC Assistant Professor recruitment"
git push
```

---

## Phase 6: NVIDIA Nemotron Alternative (Optional)

If you prefer Nemotron 3.5 Decision 8B over Gemini:

```python
# In llm.py — swap the client
from openai import OpenAI  # NVIDIA uses OpenAI-compatible API

def extract_with_nemotron(chunks: List[Dict], config: Dict) -> List[ExtractedFields]:
    client = OpenAI(
        api_key=os.environ[config["nemotron"]["api_key_env"]],
        base_url=config["nemotron"]["base_url"]
    )
    model = config["nemotron"]["model"]
    
    results = []
    for chunk in chunks:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Extract from pages {chunk['pages']}:\n{chunk['text']}"}
            ],
            temperature=0,
            max_tokens=1024,
            response_format={"type": "json_object"}
        )
        results.append(ExtractedFields.model_validate_json(response.choices[0].message.content))
    
    return results
```

Add to `config.yaml`:
```yaml
use_nemotron: false  # Set true to use Nemotron instead of Gemini
```

---

## Deliverables for Implementation

1. **New `parser/` folder** with structure above (~8 Python files, ~500 lines total vs 2000+ now)
2. **Config-driven** — no hardcoded values
3. **Token-optimized** — aggressive cleanup, smart chunking, single LLM call per chunk
4. **SQLite drafts** — simple review queue with approve/reject/export
5. **CLI** — 5 commands: `run`, `list`, `approve`, `reject`, `export`
6. **Tests** — One integration test with a sample PDF
7. **README** — Setup, usage, cost estimates

---

## Estimated Effort

| Task | Hours |
|------|-------|
| Scaffold new structure + config | 1 |
| fetch.py (reuse hp-sources logic) | 2 |
| extract.py (pypdf + Tesseract) | 1 |
| clean.py (regex cleanup) | 1 |
| chunk.py + llm.py | 1 |
| draft.py (SQLite) | 1 |
| pipeline.py + cli.py | 2 |
| Integration test + README | 1 |
| **Total** | **~10 hours** |

---

## Decision Points for You

1. **Gemini vs Nemotron**: Which API do you prefer? (Gemini 1.5 Flash is cheaper; Nemotron may be better at reasoning)
2. **Sources**: Use only `hp-sources.yaml` (12 HP gov URLs) or add more states?
3. **Fields**: Current target: `exam_name, start_date, last_date, organization, posts, apply_url, advertisement_number`. Add/remove?
4. **Review UI**: CLI is enough? Or want a simple web UI (FastAPI + Jinja2, ~2 hours extra)?
5. **Schedule**: Run manually (`parse run`) or add a cron/Windows Task Scheduler entry?

---

**Ready to implement when you approve the plan.** The new parser will be ~90% smaller, ~100x cheaper per PDF, and actually finish in seconds instead of hanging for hours.