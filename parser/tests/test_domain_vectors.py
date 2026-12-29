"""Keep Python URL validation aligned with the website's shared test vectors."""

from __future__ import annotations

import json
from pathlib import Path

from parser.config import is_allowed_url, load_allowed_domains


def test_shared_domain_test_vectors() -> None:
    root = Path(__file__).resolve().parents[2]
    vectors = json.loads((root / "shared" / "domain-test-vectors.json").read_text(encoding="utf-8"))
    rules = load_allowed_domains(root / "shared" / "allowed-domains.json")

    for vector in vectors:
        assert (
            is_allowed_url(vector["url"], rules) is vector["expectedAllowed"]
        ), f"default mismatch: {vector['name']}"
        assert (
            is_allowed_url(vector["url"], rules, strict_hosts=True) is vector["strictAllowed"]
        ), f"strict mismatch: {vector['name']}"
        assert (
            is_allowed_url(vector["url"], rules, sample_mode=True) is vector["sampleAllowed"]
        ), f"sample mismatch: {vector['name']}"
