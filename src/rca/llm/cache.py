"""Response-cache key. The key covers everything that changes the answer."""

import hashlib
import json
from typing import Any


def cache_key(
    *,
    model: str,
    prompt_version: str,
    system: str,
    user_parts: list[str],
    schema: dict[str, Any] | None,
    tools: list[dict[str, Any]] | None,
    thinking: str,
) -> str:
    """SHA-256 over everything that changes the answer to a request."""
    payload = {
        "model": model,
        "prompt_version": prompt_version,
        "system": system,
        "user_parts": user_parts,
        "schema": schema,
        "tools": tools,
        "thinking": thinking,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()
