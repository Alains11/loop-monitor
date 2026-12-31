"""End-to-end demo of The Loop, threaded by a single ``trace_id``.

One chain, five traces, same ``trace_id`` throughout (events differ):

1. Verify   ``finding.reported``  — a QA finding whose payload contains PII
2. Govern   ``traces.ingested``   — payload PII-scrubbed before storage
3. Govern   ``eval.gate_passed``  — candidate model clears the eval gate
4. Govern   ``model.promoted``    — promoted in the registry ledger
5. Operate  ``action.completed``  — an agent acts using the promoted model

Writes ``traces.jsonl`` + ``registry.json`` to the output directory, then
reads them back through the real :func:`loop_monitor.aggregate.collect_snapshot`
path and asserts every pillar is present — so the demo proves the monitor
sees the whole loop, not just that files were written.

Stdlib-only. Run from the repo root (or anywhere; the repo root is added
to ``sys.path`` so ``loop_monitor`` imports without an install)::

    python examples/e2e_demo.py --out /tmp/loop-demo
    loop-monitor serve --traces-dir /tmp/loop-demo \
        --registry /tmp/loop-demo/registry.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop_monitor.aggregate import collect_snapshot  # noqa: E402

MODEL_VERSION = "loop-demo-v1"
BASE_MODEL = "llama3.2:3b"
EVAL_SCORE = 0.92
EVAL_THRESHOLD = 0.85

# Mirrors the Govern pillar's scrubber patterns (retrain_pipeline.data.scrub_pii)
# closely enough for a self-contained demo: emails, phones, SSNs, secret tokens.
_PII_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
    (re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"), "[PHONE]"),
    (re.compile(r"\b(?:sk|api|key|token)[-_][A-Za-z0-9]{8,}\b", re.IGNORECASE), "[SECRET]"),
)


def scrub_text(text: str) -> tuple[str, int]:
    """Redact PII/secret patterns; return ``(scrubbed, redaction_count)``."""
    redactions = 0
    for pattern, replacement in _PII_PATTERNS:
        text, count = pattern.subn(replacement, text)
        redactions += count
    return text, redactions


def scrub_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Recursively PII-scrub every string key/value in ``payload``."""
    scrubbed, count = _scrub_value(payload)
    assert isinstance(scrubbed, dict)
    return scrubbed, count


def _scrub_value(value: Any) -> tuple[Any, int]:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        total = 0
        out: dict[str, Any] = {}
        for key, item in value.items():
            clean_key, key_count = scrub_text(str(key))
            clean_item, item_count = _scrub_value(item)
            out[clean_key] = clean_item
            total += key_count + item_count
        return out, total
    if isinstance(value, list):
        total = 0
        items = []
        for item in value:
            clean_item, item_count = _scrub_value(item)
            items.append(clean_item)
            total += item_count
        return items, total
    return value, 0


def _stamp(base: datetime, offset_seconds: int) -> str:
    return (base + timedelta(seconds=offset_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_demo_traces(
    trace_id: str, now: datetime | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build the five-trace chain + registry ledger for one ``trace_id``.

    Pure and deterministic given ``trace_id``/``now``, so tests and the
    daily trace script can reuse it without touching disk.
    """
    base = now or datetime.now(UTC)

    finding_payload: dict[str, Any] = {
        "category": "accessibility",
        "title": "Missing alt text on hero image",
        "detail": (
            "Reported by jane.doe@example.com (555-123-4567); "
            "account SSN on file 123-45-6789 must never reach training data."
        ),
        "url": "https://example.com/",
    }
    scrubbed_finding, redactions = scrub_payload(finding_payload)
    gate_passed = EVAL_SCORE >= EVAL_THRESHOLD
    assert gate_passed, "demo eval score must clear the gate"

    def trace(
        offset: int, repo: str, pillar: str, event: str, severity: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "trace_id": trace_id,
            "repo": repo,
            "pillar": pillar,
            "event": event,
            "severity": severity,
            "payload": payload,
            "timestamp": _stamp(base, offset),
        }

    traces = [
        trace(
            0,
            "ai-qa-website-tester",
            "verify",
            "finding.reported",
            "warning",
            finding_payload,
        ),
        trace(
            1,
            "ai-model-retrain-pipeline",
            "govern",
            "traces.ingested",
            "info",
            {
                "source_repo": "ai-qa-website-tester",
                "source_event": "finding.reported",
                "pii_redactions": redactions,
                "scrubbed_finding": scrubbed_finding,
            },
        ),
        trace(
            2,
            "ai-model-retrain-pipeline",
            "govern",
            "eval.gate_passed",
            "info",
            {
                "version": MODEL_VERSION,
                "base_model": BASE_MODEL,
                "score": EVAL_SCORE,
                "threshold": EVAL_THRESHOLD,
            },
        ),
        trace(
            3,
            "ai-model-retrain-pipeline",
            "govern",
            "model.promoted",
            "info",
            {"version": MODEL_VERSION, "base_model": BASE_MODEL, "score": EVAL_SCORE},
        ),
        trace(
            4,
            "ai-email-admin-agent",
            "operate",
            "action.completed",
            "info",
            {
                "action": "inbox.triaged",
                "drafts_created": 3,
                "model_version": MODEL_VERSION,
                "base_model": BASE_MODEL,
            },
        ),
    ]

    registry: dict[str, Any] = {
        "active_version": MODEL_VERSION,
        "models": {
            MODEL_VERSION: {
                "version": MODEL_VERSION,
                "base_model": BASE_MODEL,
                "backend": "ollama",
                "status": "promoted",
                "eval_metrics": {"score": EVAL_SCORE},
                "created_at": _stamp(base, 3),
            }
        },
        "history": [
            {"action": "promote", "version": MODEL_VERSION, "trace_id": trace_id},
        ],
    }
    return traces, registry


def run_demo(
    out_dir: str | Path,
    trace_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Write the demo chain to ``out_dir`` and verify it via the monitor.

    Returns a summary dict. Raises ``AssertionError`` if the snapshot read
    back through ``collect_snapshot`` is missing any pillar, is demo data,
    or does not show the promoted model as active.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    chain_id = trace_id or f"loop-demo-{uuid.uuid4().hex[:12]}"
    traces, registry = build_demo_traces(chain_id, now=now)

    traces_path = out / "traces.jsonl"
    traces_path.write_text("".join(json.dumps(trace) + "\n" for trace in traces), encoding="utf-8")
    registry_path = out / "registry.json"
    registry_path.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")

    snapshot = collect_snapshot(out, registry_path)
    by_pillar: dict[str, int] = snapshot["by_pillar"]
    assert snapshot["demo"] is False, "snapshot fell back to demo data"
    for pillar in ("operate", "verify", "govern"):
        assert by_pillar.get(pillar, 0) >= 1, f"pillar {pillar!r} missing from snapshot"
    assert snapshot["registry"]["active_version"] == MODEL_VERSION
    assert snapshot["findings_total"] >= 1
    assert any(event["event"] == "model.promoted" for event in snapshot["audit_events"]), (
        "promotion missing from audit events"
    )

    ingested = next(t for t in traces if t["event"] == "traces.ingested")
    return {
        "trace_id": chain_id,
        "out_dir": str(out),
        "traces_path": str(traces_path),
        "registry_path": str(registry_path),
        "events": [trace["event"] for trace in traces],
        "by_pillar": by_pillar,
        "pii_redactions": ingested["payload"]["pii_redactions"],
        "eval_score": EVAL_SCORE,
        "eval_threshold": EVAL_THRESHOLD,
        "active_version": snapshot["registry"]["active_version"],
        "total_traces": snapshot["total_traces"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="End-to-end Loop demo (one trace_id).")
    parser.add_argument("--out", default="/tmp/loop-demo", help="output directory")
    parser.add_argument("--trace-id", default=None, help="thread this trace_id (default: random)")
    args = parser.parse_args(argv)

    summary = run_demo(args.out, trace_id=args.trace_id)
    print(f"trace_id: {summary['trace_id']}")
    for event in summary["events"]:
        print(f"  {event}")
    print(
        f"PII redactions on ingest: {summary['pii_redactions']} | "
        f"eval gate: {summary['eval_score']} >= {summary['eval_threshold']} | "
        f"active model: {summary['active_version']}"
    )
    print(f"pillars in snapshot: {summary['by_pillar']} ({summary['total_traces']} traces)")
    print(f"wrote {summary['traces_path']} and {summary['registry_path']}")
    print(
        "view it: loop-monitor serve "
        f"--traces-dir {summary['out_dir']} --registry {summary['registry_path']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
