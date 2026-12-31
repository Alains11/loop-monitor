"""Tolerant trace parsing."""

from __future__ import annotations

import json
from pathlib import Path

from loop_monitor.traces import (
    find_trace_files,
    normalize_trace,
    parse_timestamp,
    read_trace_file,
    read_traces_dir,
    sort_traces,
)


def _line(**overrides: object) -> str:
    trace = {
        "trace_id": "abc123",
        "repo": "ai-qa-website-tester",
        "pillar": "verify",
        "event": "finding.reported",
        "severity": "warning",
        "payload": {"title": "Missing alt"},
        "timestamp": "2026-12-31T04:00:00Z",
    }
    trace.update(overrides)
    return json.dumps(trace)


def test_read_valid_file(tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_text(_line() + "\n" + _line(trace_id="def456") + "\n", encoding="utf-8")
    result = read_trace_file(path)
    assert len(result.traces) == 2
    assert result.skipped_lines == 0
    assert result.traces[0]["repo"] == "ai-qa-website-tester"


def test_malformed_lines_skipped_and_counted(tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_text(
        "\n".join([_line(), "not json {", "[1, 2]", "", _line(trace_id="ok2")]) + "\n",
        encoding="utf-8",
    )
    result = read_trace_file(path)
    assert [t["trace_id"] for t in result.traces] == ["abc123", "ok2"]
    assert result.skipped_lines == 2


def test_missing_file_reads_empty(tmp_path: Path) -> None:
    result = read_trace_file(tmp_path / "nope.jsonl")
    assert result.traces == []
    assert result.files == []


def test_normalize_defaults_and_coercion() -> None:
    trace = normalize_trace({"pillar": "VERIFY", "severity": "loud", "payload": "oops"})
    assert trace is not None
    assert trace["pillar"] == "verify"
    assert trace["severity"] == "info"
    assert trace["payload"] == {"value": "oops"}
    assert trace["repo"] == "unknown"
    assert trace["event"] == "unknown"
    assert trace["timestamp"] == ""


def test_normalize_keeps_unknown_pillar_and_drops_extras() -> None:
    trace = normalize_trace({"pillar": "observe", "extra_field": 1, "repo": "x"})
    assert trace is not None
    assert trace["pillar"] == "observe"
    assert "extra_field" not in trace


def test_normalize_rejects_non_dict() -> None:
    assert normalize_trace([1, 2]) is None
    assert normalize_trace("trace") is None
    assert normalize_trace(None) is None


def test_read_traces_dir_recursive(tmp_path: Path) -> None:
    (tmp_path / "a.jsonl").write_text(_line() + "\n", encoding="utf-8")
    sub = tmp_path / "verify"
    sub.mkdir()
    (sub / "b.jsonl").write_text(_line(trace_id="nested") + "\n", encoding="utf-8")
    (tmp_path / "ignore.txt").write_text(_line(trace_id="txt") + "\n", encoding="utf-8")
    result = read_traces_dir(tmp_path)
    assert {t["trace_id"] for t in result.traces} == {"abc123", "nested"}
    assert len(result.files) == 2


def test_find_trace_files_accepts_single_file(tmp_path: Path) -> None:
    path = tmp_path / "one.jsonl"
    path.write_text(_line() + "\n", encoding="utf-8")
    assert find_trace_files(path) == [path]
    assert find_trace_files(tmp_path / "missing") == []


def test_parse_timestamp_variants() -> None:
    assert parse_timestamp("2026-12-31T04:00:00Z") is not None
    assert parse_timestamp("2026-12-31T04:00:00+02:00") is not None
    assert parse_timestamp("2026-12-31") is not None
    assert parse_timestamp("yesterday-ish") is None
    assert parse_timestamp("") is None
    assert parse_timestamp(None) is None


def test_sort_traces_oldest_first_bad_timestamps_first() -> None:
    traces = [
        {"timestamp": "2026-12-31T05:00:00Z"},
        {"timestamp": "garbage"},
        {"timestamp": "2026-12-31T04:00:00Z"},
    ]
    ordered = sort_traces(traces)  # type: ignore[arg-type]
    assert [t["timestamp"] for t in ordered] == [
        "garbage",
        "2026-12-31T04:00:00Z",
        "2026-12-31T05:00:00Z",
    ]
