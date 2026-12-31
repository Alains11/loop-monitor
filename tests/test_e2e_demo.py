"""End-to-end demo chain + daily trace flow."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from loop_monitor.aggregate import collect_snapshot

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)


def _load(name: str, relative: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


demo = _load("e2e_demo", "examples/e2e_demo.py")
daily = _load("daily_traces", "scripts/daily_traces.py")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_chain_threads_one_trace_id_through_all_pillars() -> None:
    traces, _registry = demo.build_demo_traces("chain-1", now=NOW)
    assert {t["trace_id"] for t in traces} == {"chain-1"}
    assert [t["event"] for t in traces] == [
        "finding.reported",
        "traces.ingested",
        "eval.gate_passed",
        "model.promoted",
        "action.completed",
    ]
    assert [t["pillar"] for t in traces] == ["verify", "govern", "govern", "govern", "operate"]
    # Timestamps strictly increase along the chain.
    stamps = [t["timestamp"] for t in traces]
    assert stamps == sorted(stamps) and len(set(stamps)) == len(stamps)


def test_ingest_scrubs_pii_from_finding() -> None:
    traces, _registry = demo.build_demo_traces("chain-1", now=NOW)
    finding = traces[0]["payload"]["detail"]
    assert "jane.doe@example.com" in finding  # PII present at Verify time
    ingested = traces[1]["payload"]
    assert ingested["pii_redactions"] >= 3  # email + phone + SSN
    scrubbed = json.dumps(ingested["scrubbed_finding"])
    assert "jane.doe@example.com" not in scrubbed
    assert "555-123-4567" not in scrubbed
    assert "123-45-6789" not in scrubbed
    assert "[EMAIL]" in scrubbed and "[PHONE]" in scrubbed and "[SSN]" in scrubbed


def test_operate_uses_promoted_model() -> None:
    traces, registry = demo.build_demo_traces("chain-1", now=NOW)
    promoted = next(t for t in traces if t["event"] == "model.promoted")
    action = next(t for t in traces if t["event"] == "action.completed")
    assert action["payload"]["model_version"] == promoted["payload"]["version"]
    assert registry["active_version"] == promoted["payload"]["version"]
    gate = next(t for t in traces if t["event"] == "eval.gate_passed")
    assert gate["payload"]["score"] >= gate["payload"]["threshold"]


def test_run_demo_writes_files_and_snapshot_sees_all_pillars(tmp_path: Path) -> None:
    summary = demo.run_demo(tmp_path / "out", trace_id="chain-9", now=NOW)
    assert summary["trace_id"] == "chain-9"
    assert summary["by_pillar"] == {"operate": 1, "verify": 1, "govern": 3}
    assert summary["active_version"] == demo.MODEL_VERSION

    traces = _read_jsonl(Path(summary["traces_path"]))
    assert len(traces) == 5
    assert {t["trace_id"] for t in traces} == {"chain-9"}

    snapshot = collect_snapshot(tmp_path / "out", Path(summary["registry_path"]))
    assert snapshot["demo"] is False
    assert snapshot["findings_total"] == 1
    assert snapshot["registry"]["source"] == "file"
    assert snapshot["registry"]["active_model"]["version"] == demo.MODEL_VERSION


def test_demo_cli(tmp_path: Path) -> None:
    out = tmp_path / "loop-demo"
    result = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "e2e_demo.py"), "--out", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "finding.reported" in result.stdout
    assert "model.promoted" in result.stdout
    assert (out / "traces.jsonl").is_file()
    assert (out / "registry.json").is_file()


def test_daily_traces_appends_dated_file_and_is_idempotent(tmp_path: Path) -> None:
    day = date(2026, 12, 31)
    first = daily.append_daily_traces(tmp_path, day=day, now=NOW)
    assert first["appended"] is True
    assert first["trace_id"] == "daily-20261231"
    day_path = tmp_path / "2026-12-31.jsonl"
    assert Path(first["traces_path"]) == day_path
    assert len(_read_jsonl(day_path)) == 5
    assert (tmp_path / "registry.json").is_file()

    second = daily.append_daily_traces(tmp_path, day=day, now=NOW)
    assert second["appended"] is False
    assert len(_read_jsonl(day_path)) == 5  # no duplicate chain

    snapshot = collect_snapshot(tmp_path, tmp_path / "registry.json")
    assert snapshot["demo"] is False
    assert snapshot["by_pillar"] == {"operate": 1, "verify": 1, "govern": 3}


def test_daily_traces_next_day_appends_new_chain(tmp_path: Path) -> None:
    daily.append_daily_traces(tmp_path, day=date(2026, 12, 31), now=NOW)
    nxt = daily.append_daily_traces(
        tmp_path, day=date(2027, 1, 1), now=datetime(2027, 1, 1, 6, 0, tzinfo=UTC)
    )
    assert nxt["appended"] is True
    assert nxt["trace_id"] == "daily-20270101"
    snapshot = collect_snapshot(tmp_path, tmp_path / "registry.json")
    assert snapshot["total_traces"] == 10
