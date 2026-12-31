"""Aggregation, demo fallback, and registry client."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from loop_monitor.aggregate import build_snapshot, collect_snapshot, demo_traces
from loop_monitor.registry import load_registry, normalize_registry


def _trace(repo: str, pillar: str, event: str, severity: str, ts: str) -> dict[str, Any]:
    return {
        "trace_id": f"{repo}-{event}-{ts}",
        "repo": repo,
        "pillar": pillar,
        "event": event,
        "severity": severity,
        "payload": {"title": "T"},
        "timestamp": ts,
    }


TRACES = [
    _trace("ai-email-admin-agent", "operate", "inbox.triaged", "info", "2026-12-31T01:00:00Z"),
    _trace("ai-qa-website-tester", "verify", "finding.reported", "warning", "2026-12-31T02:00:00Z"),
    _trace("ai-qa-app-tester", "verify", "finding.reported", "error", "2026-12-31T03:00:00Z"),
    _trace("ai-model-retrain-pipeline", "govern", "model.promoted", "info", "2026-12-31T04:00:00Z"),
    _trace("ai-email-admin-agent", "operate", "draft.created", "info", "2026-12-31T05:00:00Z"),
]


def test_build_snapshot_counts() -> None:
    snapshot = build_snapshot(TRACES, load_registry(None))
    assert snapshot["total_traces"] == 5
    assert snapshot["by_pillar"] == {"operate": 2, "verify": 2, "govern": 1}
    assert snapshot["by_severity"]["error"] == 1
    assert snapshot["by_severity"]["critical"] == 0
    assert snapshot["by_event"]["finding.reported"] == 2
    assert snapshot["demo"] is False


def test_latest_per_repo_and_recent_order() -> None:
    snapshot = build_snapshot(TRACES, load_registry(None))
    latest = snapshot["latest_per_repo"]["ai-email-admin-agent"]
    assert latest["event"] == "draft.created"
    assert snapshot["recent"][0]["event"] == "draft.created"
    assert snapshot["recent"][-1]["event"] == "inbox.triaged"


def test_findings_and_audit_extraction() -> None:
    snapshot = build_snapshot(TRACES, load_registry(None))
    assert snapshot["findings_total"] == 2
    assert snapshot["findings"][0]["repo"] == "ai-qa-app-tester"  # newest first
    assert snapshot["audit_total"] == 1
    assert snapshot["audit_events"][0]["event"] == "model.promoted"


def test_collect_snapshot_demo_when_no_files(tmp_path: Path) -> None:
    snapshot = collect_snapshot(tmp_path / "empty", None)
    assert snapshot["demo"] is True
    assert snapshot["total_traces"] == len(demo_traces())
    assert snapshot["registry"]["source"] == "demo"


def test_collect_snapshot_live_from_dir(tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_text("\n".join(json.dumps(t) for t in TRACES) + "\n", encoding="utf-8")
    snapshot = collect_snapshot(tmp_path, None)
    assert snapshot["demo"] is False
    assert snapshot["total_traces"] == 5
    assert snapshot["files"] == [str(path)]


def test_registry_none_is_demo_without_error() -> None:
    registry = load_registry(None)
    assert registry["source"] == "demo"
    assert registry["error"] is None
    assert registry["active_model"]["version"] == "demo-v1"


def test_registry_missing_file_falls_back_with_error(tmp_path: Path) -> None:
    registry = load_registry(tmp_path / "nope.json")
    assert registry["source"] == "demo"
    assert "not found" in registry["error"]


def test_registry_ledger_file_shape_and_sanitizing(tmp_path: Path) -> None:
    ledger = {
        "active_version": "v2",
        "models": {
            "v1": {"version": "v1", "base_model": "llama3.2:3b", "status": "rolled_back"},
            "v2": {
                "version": "v2",
                "base_model": "qwen2.5:7b",
                "status": "promoted",
                "adapter_path": "/secret/path",
                "dataset_sha256": "deadbeef",
                "hyperparameters": {"lr": 0.1},
                "eval_metrics": {"score": 0.91},
            },
        },
        "history": [{"action": "promote", "version": "v2"}],
    }
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(ledger), encoding="utf-8")
    registry = load_registry(path)
    assert registry["source"] == "file"
    assert registry["active_version"] == "v2"
    assert registry["active_model"]["base_model"] == "qwen2.5:7b"
    assert "adapter_path" not in registry["active_model"]
    assert "dataset_sha256" not in registry["active_model"]
    assert "hyperparameters" not in registry["active_model"]
    assert len(registry["models"]) == 2
    assert registry["history"][0]["action"] == "promote"


def test_registry_single_entry_shape() -> None:
    entry = {"version": "v9", "base_model": "mistral:7b", "status": "promoted"}
    registry = normalize_registry(entry, source="url")
    assert registry["active_version"] == "v9"
    assert registry["active_model"]["version"] == "v9"
    assert len(registry["models"]) == 1


def test_registry_garbage_falls_back() -> None:
    assert normalize_registry([1, 2], source="url")["source"] == "demo"
    assert normalize_registry({"models": []}, source="file")["source"] == "demo"
    assert normalize_registry({"error": "No active model"}, source="url")["source"] == "demo"
