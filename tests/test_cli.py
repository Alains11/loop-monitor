"""CLI snapshot smoke."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from loop_monitor.cli import main


def test_snapshot_cli_demo(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["snapshot"]) == 0
    snapshot = json.loads(capsys.readouterr().out)
    assert snapshot["demo"] is True
    assert snapshot["registry"]["active_model"]["version"] == "demo-v1"


def test_snapshot_cli_live_dir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    trace = {
        "trace_id": "x1",
        "repo": "ai-stock-earnings-agent",
        "pillar": "operate",
        "event": "digest.published",
        "severity": "info",
        "payload": {},
        "timestamp": "2026-12-31T04:00:00Z",
    }
    (tmp_path / "stock.jsonl").write_text(json.dumps(trace) + "\n", encoding="utf-8")
    assert main(["snapshot", "--traces-dir", str(tmp_path)]) == 0
    snapshot = json.loads(capsys.readouterr().out)
    assert snapshot["demo"] is False
    assert snapshot["by_pillar"]["operate"] == 1
