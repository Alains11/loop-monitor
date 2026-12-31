"""Aggregation: traces + registry -> one dashboard snapshot.

The snapshot is the single source of truth for both the HTML dashboard
and the owner chat, so what you see is exactly what chat answers from.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from loop_monitor.registry import load_registry
from loop_monitor.traces import PILLARS, SEVERITIES, read_traces_dir, sort_traces

FINDING_EVENT = "finding.reported"
AUDIT_EVENTS = ("model.promoted", "model.rolled_back", "traces.ingested")
RECENT_LIMIT = 20
FINDINGS_LIMIT = 20
AUDIT_LIMIT = 20

# The six suite repos and their pillars, for demo data and empty states.
SUITE_REPOS: dict[str, str] = {
    "ai-email-admin-agent": "operate",
    "ai-stock-earnings-agent": "operate",
    "ai-travel-card-agent": "operate",
    "ai-qa-website-tester": "verify",
    "ai-qa-app-tester": "verify",
    "ai-model-retrain-pipeline": "govern",
}


def _counts(traces: list[dict[str, Any]], key: str, known: tuple[str, ...] = ()) -> dict[str, int]:
    counter = Counter(str(trace.get(key, "unknown")) for trace in traces)
    ordered = {name: counter.pop(name, 0) for name in known}
    ordered.update(sorted(counter.items()))
    return ordered


def build_snapshot(
    traces: list[dict[str, Any]],
    registry: dict[str, Any],
    *,
    demo: bool = False,
    skipped_lines: int = 0,
    files: list[str] | None = None,
) -> dict[str, Any]:
    """Build the dashboard snapshot from normalized traces + registry."""
    ordered = sort_traces(traces)
    latest_per_repo: dict[str, dict[str, Any]] = {}
    for trace in ordered:  # oldest-first, so later writes win
        latest_per_repo[str(trace["repo"])] = trace

    findings = [t for t in ordered if t["event"] == FINDING_EVENT]
    audit = [t for t in ordered if t["event"] in AUDIT_EVENTS or t["pillar"] == "govern"]
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "demo": demo,
        "total_traces": len(ordered),
        "skipped_lines": skipped_lines,
        "files": files or [],
        "by_pillar": _counts(ordered, "pillar", PILLARS),
        "by_repo": _counts(ordered, "repo"),
        "by_severity": _counts(ordered, "severity", SEVERITIES),
        "by_event": _counts(ordered, "event"),
        "latest_per_repo": latest_per_repo,
        "findings": findings[-FINDINGS_LIMIT:][::-1],
        "findings_total": len(findings),
        "audit_events": audit[-AUDIT_LIMIT:][::-1],
        "audit_total": len(audit),
        "recent": ordered[-RECENT_LIMIT:][::-1],
        "registry": registry,
    }


def demo_traces(now: datetime | None = None) -> list[dict[str, Any]]:
    """Built-in demo traces so a fresh install shows the shape of The Loop."""
    base = now or datetime.now(timezone.utc)

    def trace(
        minutes_ago: int,
        repo: str,
        event: str,
        severity: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        stamp = (base - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {
            "trace_id": f"demo-{repo}-{event}",
            "repo": repo,
            "pillar": SUITE_REPOS[repo],
            "event": event,
            "severity": severity,
            "payload": payload,
            "timestamp": stamp,
        }

    return [
        trace(180, "ai-email-admin-agent", "inbox.triaged", "info", {"drafts": 4}),
        trace(150, "ai-stock-earnings-agent", "digest.published", "info", {"tickers": 6}),
        trace(120, "ai-travel-card-agent", "points.checked", "info", {"programs": 3}),
        trace(
            90,
            "ai-qa-website-tester",
            FINDING_EVENT,
            "warning",
            {"category": "accessibility", "title": "Missing alt text (demo)"},
        ),
        trace(
            60,
            "ai-qa-app-tester",
            FINDING_EVENT,
            "error",
            {"category": "crash", "title": "Demo crash on launch"},
        ),
        trace(30, "ai-model-retrain-pipeline", "traces.ingested", "info", {"count": 2}),
        trace(
            10,
            "ai-model-retrain-pipeline",
            "model.promoted",
            "info",
            {"version": "demo-v1"},
        ),
    ]


def collect_snapshot(
    traces_dir: str | Path | None = None,
    registry_source: str | Path | None = None,
) -> dict[str, Any]:
    """Read traces + registry from disk/URL and build the snapshot.

    No trace files (or zero readable traces) means demo mode: the
    dashboard renders demo data, clearly flagged, instead of a blank page.
    """
    registry = load_registry(registry_source)
    if traces_dir is None:
        return build_snapshot(demo_traces(), registry, demo=True)
    result = read_traces_dir(traces_dir)
    if not result.traces:
        return build_snapshot(
            demo_traces(),
            registry,
            demo=True,
            skipped_lines=result.skipped_lines,
            files=result.files,
        )
    return build_snapshot(
        result.traces,
        registry,
        demo=False,
        skipped_lines=result.skipped_lines,
        files=result.files,
    )
