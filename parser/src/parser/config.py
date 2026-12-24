"""Configuration, environment, and source registry loaders."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from dotenv import load_dotenv

PARSER_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = PARSER_ROOT.parent


def load_env(env_path: Path | None = None) -> None:
    """Load environment variables from parser/.env without overriding existing env."""
    target = env_path or (PARSER_ROOT / ".env")
    if target.exists():
        load_dotenv(target, override=False)


def resolve_path(value: str | Path, base: Path = PARSER_ROOT) -> Path:
    """Resolve a path relative to the parser root when not absolute."""
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load config.yaml and apply safe env overrides."""
    load_env()
    target = resolve_path(config_path) if config_path else (PARSER_ROOT / "config.yaml")
    with target.open("r", encoding="utf-8") as f:
        config: dict[str, Any] = yaml.safe_load(f) or {}

    if os.environ.get("GEMINI_MODEL"):
        config.setdefault("gemini", {})["model"] = os.environ["GEMINI_MODEL"].strip()

    if os.environ.get("GEMINI_FALLBACK_MODELS"):
        fallbacks = [
            m.strip() for m in os.environ["GEMINI_FALLBACK_MODELS"].split(",") if m.strip()
        ]
        if fallbacks:
            config.setdefault("gemini", {})["fallback_models"] = fallbacks

    if os.environ.get("GEMINI_CALL_DELAY"):
        try:
            config.setdefault("gemini", {})["request_delay_seconds"] = float(
                os.environ["GEMINI_CALL_DELAY"]
            )
        except ValueError:
            pass

    return config


def load_sources(sources_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load source definitions from sources.yaml."""
    target = resolve_path(sources_path) if sources_path else (PARSER_ROOT / "sources.yaml")
    if not target.exists():
        return []
    with target.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    sources = data.get("sources", [])
    return [s for s in sources if isinstance(s, dict) and s.get("url")]


def load_allowed_domains(allowed_path: str | Path | None = None) -> dict[str, list[str]]:
    """Load allowed official domain rules from shared/allowed-domains.json."""
    target = (
        resolve_path(allowed_path)
        if allowed_path
        else (REPO_ROOT / "shared" / "allowed-domains.json")
    )
    if not target.exists():
        return {"suffixes": [], "explicit": [], "sampleOnly": []}
    with target.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return {
        "suffixes": [s.lower() for s in data.get("suffixes", [])],
        "explicit": [d.lower() for d in data.get("explicit", [])],
        "sampleOnly": [d.lower() for d in data.get("sampleOnly", [])],
    }


def is_allowed_url(url: str, allowed_domains: dict[str, list[str]]) -> bool:
    """Return True if URL uses http(s) and its hostname matches allowed official domains."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip(".")
    if host.startswith("www."):
        host_no_www = host[4:]
    else:
        host_no_www = host

    explicit = set(allowed_domains.get("explicit", []))
    if host in explicit or host_no_www in explicit:
        return True

    for suffix in allowed_domains.get("suffixes", []):
        norm = suffix.lower()
        if not norm.startswith("."):
            norm = f".{norm}"
        if host.endswith(norm):
            return True

    return False
