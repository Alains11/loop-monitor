# Vendored fallback copy. Delete once loop-core is published and depended on.
"""Tolerant reader for the suite trace contract.

Every suite repo emits JSONL traces with exactly these fields::

    trace_id   str
    repo       str, e.g. "ai-qa-website-tester"
    pillar     "operate" | "verify" | "govern"
    event      str, dotted, e.g. "finding.reported"
    severity   "debug" | "info" | "warning" | "error" | "critical"
    payload    dict
    timestamp  ISO-8601 UTC, e.g. "2026-12-31T04:00:00Z"

Emitters validate strictly; this monitor reads tolerantly. A dashboard
must never go blank because one repo wrote a sloppy line, so malformed
lines are skipped and counted, missing fields get safe defaults, and
unknown pillars/severities are coerced rather than rejected.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PILLARS = ("operate", "verify", "govern")
SEVERITIES = ("debug", "info", "warning", "error", "critical")
TRACE_FIELDS = (
    "trace_id",
    "repo",
    "pillar",
    "event",
    "severity",
    "payload",
    "timestamp",
)

# Severity rank for "worst first" ordering; higher is worse.
SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES)}


def parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp tolerantly; ``None`` if unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _clean_str(value: Any, default: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return default


def normalize_trace(obj: Any, fallback_id: str = "unknown") -> dict[str, Any] | None:
    """Normalize one decoded JSON value into a trace dict, or ``None``.

    Only non-dict values are rejected. Everything else is coerced:
    missing/blank strings get defaults, pillar is lowercased (unknown
    pillars are kept so new pillars show up instead of vanishing),
    unknown severity becomes ``"info"``, non-dict payload becomes
    ``{"value": ...}``, and extra fields are dropped.
    """
    if not isinstance(obj, dict):
        return None
    pillar = _clean_str(obj.get("pillar"), "unknown").lower()
    severity = _clean_str(obj.get("severity"), "info").lower()
    if severity not in SEVERITIES:
        severity = "info"
    payload = obj.get("payload")
    if not isinstance(payload, dict):
        payload = {} if payload is None else {"value": payload}
    timestamp = obj.get("timestamp")
    return {
        "trace_id": _clean_str(obj.get("trace_id"), fallback_id),
        "repo": _clean_str(obj.get("repo"), "unknown"),
        "pillar": pillar,
        "event": _clean_str(obj.get("event"), "unknown"),
        "severity": severity,
        "payload": payload,
        "timestamp": timestamp if isinstance(timestamp, str) else "",
    }


@dataclass
class TraceReadResult:
    """Traces read from disk plus how much was skipped and where from."""

    traces: list[dict[str, Any]] = field(default_factory=list)
    skipped_lines: int = 0
    files: list[str] = field(default_factory=list)


def read_trace_file(path: str | Path) -> TraceReadResult:
    """Read one JSONL file tolerantly; missing file reads as empty."""
    target = Path(path)
    result = TraceReadResult(files=[str(target)] if target.is_file() else [])
    if not target.is_file():
        return result
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        result.skipped_lines += 1
        return result
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            decoded = json.loads(line)
        except json.JSONDecodeError:
            result.skipped_lines += 1
            continue
        trace = normalize_trace(decoded, fallback_id=f"{target.name}:{number}")
        if trace is None:
            result.skipped_lines += 1
            continue
        result.traces.append(trace)
    return result


def find_trace_files(traces_dir: str | Path) -> list[Path]:
    """All ``*.jsonl`` files under a directory (recursive), sorted.

    A path that is itself a ``.jsonl`` file counts as a one-file dir, so
    ``--traces-dir`` accepts either a folder of per-repo logs or one log.
    """
    root = Path(traces_dir)
    if root.is_file():
        return [root]
    if not root.is_dir():
        return []
    return sorted(root.rglob("*.jsonl"))


def read_traces_dir(traces_dir: str | Path) -> TraceReadResult:
    """Read every trace file under ``traces_dir``, merged in file order."""
    combined = TraceReadResult()
    for path in find_trace_files(traces_dir):
        part = read_trace_file(path)
        combined.traces.extend(part.traces)
        combined.skipped_lines += part.skipped_lines
        combined.files.extend(part.files)
    return combined


def sort_traces(traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Traces oldest-first; unparseable timestamps sort first (epoch)."""
    epoch = datetime.min.replace(tzinfo=UTC)
    return sorted(traces, key=lambda t: parse_timestamp(t.get("timestamp")) or epoch)
