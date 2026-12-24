"""Structured LLM extraction via Gemini (default) or NVIDIA Nemotron (optional)."""

from __future__ import annotations

import os
import re
import time
from typing import Any

from pydantic import BaseModel, Field

SYSTEM_PROMPT = """You are an expert at extracting structured data from Indian government recruitment notifications.
First classify whether the document is a job/vacancy recruitment notification (set is_recruitment=true).
Set is_recruitment=false for weather bulletins, student/admission/entrance-test notices (e.g. B.Sc/M.Sc/UGET),
roll-number or exam-venue lists, budget/office orders, tenders, or unrelated circulars.
Extract ONLY the fields listed. Return null for missing info. Never guess or invent URLs, dates, counts, or names.
If OCR text has garbled spelling in the organization name, prefer the Source Organization hint if it matches.
Dates must be in the exact format as written in the document (e.g., "15 March 2027", "15.03.2027").
Return valid JSON only."""


class ExtractedPost(BaseModel):
    post_name: str | None = Field(None, description="Name of the post")
    category: str | None = Field(None, description="Reservation category, if listed")
    count: int | None = Field(None, description="Number of vacancies for this post/category")


class ExtractedFields(BaseModel):
    is_recruitment: bool = Field(
        True,
        description="True only for job/vacancy recruitment notifications (not admissions/weather/roll lists/internal orders)",
    )
    doc_type: str | None = Field(
        None,
        description="One of: recruitment, corrigendum, exam_notice, admission, weather, roll_list, office_order, other",
    )
    exam_name: str | None = Field(None, description="Name of the exam or recruitment")
    organization: str | None = Field(None, description="Issuing organization")
    start_date: str | None = Field(None, description="Application start date as written")
    last_date: str | None = Field(None, description="Application last date as written")
    posts: list[ExtractedPost] | None = Field(None, description="Posts with category and count")
    apply_url: str | None = Field(None, description="Direct application or notification URL")
    advertisement_number: str | None = Field(None, description="Advertisement/notification number")
    confidence: float = Field(0.0, ge=0.0, le=1.0, description="Extraction confidence 0-1")


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text


def _build_chunk_prompt(chunk: dict[str, Any], organization_hint: str | None = None) -> str:
    hint_line = f"Source Organization hint: {organization_hint}\n" if organization_hint else ""
    return f"""{SYSTEM_PROMPT}

{hint_line}Document chunk (pages {chunk['pages']}):
{chunk['text']}

Extract the following fields as JSON:
- is_recruitment (boolean)
- doc_type
- exam_name
- organization
- start_date
- last_date
- posts (array of {{post_name, category, count}})
- apply_url
- advertisement_number
- confidence (0-1)
"""


def _is_retryable_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return any(code in msg for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "DEADLINE"))


def extract_with_gemini(
    chunks: list[dict[str, Any]],
    config: dict[str, Any],
    organization_hint: str | None = None,
    stop_if_non_recruitment: bool = True,
) -> list[ExtractedFields]:
    """Run one structured Gemini call per chunk with retry and fallback models."""
    from google import genai
    from google.genai import types

    gemini_cfg = config.get("gemini", {})
    api_key_env = str(gemini_cfg.get("api_key_env", "GEMINI_API_KEY"))
    api_key = os.environ.get(api_key_env)
    if not api_key:
        raise RuntimeError(f"Missing required environment variable: {api_key_env}")

    primary_model = str(gemini_cfg.get("model", "gemini-3.5-flash-lite"))
    fallback_models = [str(m) for m in gemini_cfg.get("fallback_models", []) if m != primary_model]
    models = [primary_model, *fallback_models]

    temperature = float(gemini_cfg.get("temperature", 0))
    max_tokens = int(gemini_cfg.get("max_output_tokens", 1024))
    delay_s = float(gemini_cfg.get("request_delay_seconds", 0))
    max_retries = int(gemini_cfg.get("max_retries", 2))
    backoff_s = float(gemini_cfg.get("retry_backoff_seconds", 2.0))

    client = genai.Client(api_key=api_key)
    results: list[ExtractedFields] = []

    for idx, chunk in enumerate(chunks):
        if idx > 0 and delay_s > 0:
            time.sleep(delay_s)

        prompt = _build_chunk_prompt(chunk, organization_hint=organization_hint)
        last_exc: Exception | None = None
        parsed: ExtractedFields | None = None

        for model in models:
            for attempt in range(max_retries + 1):
                try:
                    response = client.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=temperature,
                            max_output_tokens=max_tokens,
                            response_mime_type="application/json",
                            response_schema=ExtractedFields,
                        ),
                    )
                    payload = _strip_json_fences(response.text or "{}")
                    parsed = ExtractedFields.model_validate_json(payload)
                    break
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if not _is_retryable_error(exc):
                        break
                    if attempt < max_retries:
                        time.sleep(backoff_s * (2**attempt))
            if parsed is not None:
                break

        if parsed is None:
            raise last_exc or RuntimeError("Gemini extraction failed with no response")

        results.append(parsed)
        if stop_if_non_recruitment and idx == 0 and not parsed.is_recruitment:
            break

    return results


def extract_with_nemotron(
    chunks: list[dict[str, Any]],
    config: dict[str, Any],
    organization_hint: str | None = None,
    stop_if_non_recruitment: bool = True,
) -> list[ExtractedFields]:
    """Optional OpenAI-compatible extractor for NVIDIA Nemotron."""
    from openai import OpenAI

    nem_cfg = config.get("nemotron", {})
    api_key_env = str(nem_cfg.get("api_key_env", "NVIDIA_API_KEY"))
    api_key = os.environ.get(api_key_env)
    if not api_key:
        raise RuntimeError(f"Missing required environment variable: {api_key_env}")

    client = OpenAI(api_key=api_key, base_url=str(nem_cfg["base_url"]))
    model = str(nem_cfg["model"])
    results: list[ExtractedFields] = []

    for idx, chunk in enumerate(chunks):
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": _build_chunk_prompt(chunk, organization_hint=organization_hint),
                },
            ],
            temperature=0,
            max_tokens=1024,
            response_format={"type": "json_object"},
        )
        raw = response.choices[0].message.content or "{}"
        parsed = ExtractedFields.model_validate_json(_strip_json_fences(raw))
        results.append(parsed)
        if stop_if_non_recruitment and idx == 0 and not parsed.is_recruitment:
            break

    return results


def extract_chunks(
    chunks: list[dict[str, Any]],
    config: dict[str, Any],
    organization_hint: str | None = None,
    stop_if_non_recruitment: bool = True,
) -> list[ExtractedFields]:
    """Dispatch extraction to Gemini (default) or Nemotron based on config."""
    if not chunks:
        return []
    if config.get("use_nemotron", False):
        return extract_with_nemotron(
            chunks,
            config,
            organization_hint=organization_hint,
            stop_if_non_recruitment=stop_if_non_recruitment,
        )
    return extract_with_gemini(
        chunks,
        config,
        organization_hint=organization_hint,
        stop_if_non_recruitment=stop_if_non_recruitment,
    )
