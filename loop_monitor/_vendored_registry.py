# Vendored fallback copy. Delete once loop-core is published and depended on.
"""Model registry client for the Govern pillar.

The registry lives in ``ai-model-retrain-pipeline``. This monitor only
reads it, from whichever source is configured:

- a JSON file (the on-disk ledger:
  ``{"active_version": ..., "models": {version: entry}, "history": [...]}``),
- an HTTP URL (the Govern dashboard's loopback registry API, e.g.
  ``http://127.0.0.1:8080/api/registry/active`` or ``.../models``), or
- nothing / anything unreadable, which falls back to clearly-labelled
  demo data so the dashboard still renders.

Normalized shape returned by :func:`load_registry`::

    {
      "source": "file" | "url" | "demo",
      "active_version": str | None,
      "active_model": entry dict | None,
      "models": [entry dict, ...],
      "history": [event dict, ...],
      "error": str | None,   # why demo fallback happened, if it did
    }

Entries are passed through as-is except that sensitive fields (adapter
paths, dataset hashes, hyperparameters) are stripped: the monitor shows
which model is active and how it scored, never where its weights live.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# Fields never surfaced by the monitor, mirroring the Govern chat snapshot.
SENSITIVE_FIELDS = ("adapter_path", "dataset_sha256", "hyperparameters")

DEMO_ACTIVE_MODEL: dict[str, Any] = {
    "version": "demo-v1",
    "base_model": "llama3.2:3b",
    "backend": "ollama",
    "status": "promoted",
    "eval_metrics": {"score": 0.87},
    "created_at": "2026-12-31T00:00:00Z",
}


def _sanitize_entry(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    return {k: v for k, v in entry.items() if k not in SENSITIVE_FIELDS}


def _demo_registry(error: str | None = None) -> dict[str, Any]:
    return {
        "source": "demo",
        "active_version": DEMO_ACTIVE_MODEL["version"],
        "active_model": dict(DEMO_ACTIVE_MODEL),
        "models": [dict(DEMO_ACTIVE_MODEL)],
        "history": [],
        "error": error,
    }


def normalize_registry(raw: Any, source: str) -> dict[str, Any]:
    """Normalize any known registry payload shape; demo on garbage.

    Accepted shapes: the on-disk ledger (``models`` as dict or list), the
    ``/api/registry/models`` response, the ``/api/registry/active``
    single-entry response, and ``{"model": entry}`` wrappers.
    """
    if not isinstance(raw, dict):
        return _demo_registry(f"registry payload was {type(raw).__name__}, not an object")

    models_raw = raw.get("models")
    models: list[dict[str, Any]] = []
    if isinstance(models_raw, dict):
        models = [e for e in (_sanitize_entry(v) for v in models_raw.values()) if e]
    elif isinstance(models_raw, list):
        models = [e for e in (_sanitize_entry(v) for v in models_raw) if e]

    active_version = raw.get("active_version")
    if not isinstance(active_version, str) or not active_version:
        active_version = None

    active_model = _sanitize_entry(raw.get("model")) or _sanitize_entry(raw.get("active_model"))
    if active_model is None and active_version is not None:
        active_model = next((m for m in models if m.get("version") == active_version), None)
    if active_model is None and "version" in raw and "base_model" in raw:
        # Single-entry response from GET /api/registry/active.
        active_model = _sanitize_entry(raw)
    if active_model is not None:
        if active_version is None and isinstance(active_model.get("version"), str):
            active_version = active_model["version"]
        if not any(m.get("version") == active_model.get("version") for m in models):
            models.append(active_model)

    history_raw = raw.get("history")
    history = (
        [h for h in history_raw if isinstance(h, dict)] if isinstance(history_raw, list) else []
    )

    if active_model is None and not models:
        return _demo_registry("registry payload had no models")
    return {
        "source": source,
        "active_version": active_version,
        "active_model": active_model,
        "models": sorted(models, key=lambda m: str(m.get("version", ""))),
        "history": history,
        "error": None,
    }


def load_registry(source: str | Path | None, timeout: float = 2.0) -> dict[str, Any]:
    """Load the registry from a file path or http(s) URL; demo fallback.

    ``None``/empty means "not configured" and returns demo data with no
    error. A configured-but-unreadable source also returns demo data,
    with ``error`` explaining why, so the dashboard can say so honestly.
    """
    if source is None or (isinstance(source, str) and not source.strip()):
        return _demo_registry()
    text = str(source).strip()
    if text.startswith(("http://", "https://")):
        try:
            request = urllib.request.Request(text, headers={"Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError, urllib.error.URLError) as exc:
            return _demo_registry(f"could not read registry URL: {exc}")
        return normalize_registry(raw, source="url")
    path = Path(text)
    if not path.is_file():
        return _demo_registry(f"registry file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _demo_registry(f"could not read registry file: {exc}")
    return normalize_registry(raw, source="file")
