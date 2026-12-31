"""Daily trace flow: append one Loop chain per day to a traces directory.

Built for cron. Each run appends the five-trace demo chain (Verify finding
-> Govern ingest/gate/promote -> Operate action, one ``trace_id``) to
``<traces-dir>/YYYY-MM-DD.jsonl`` and refreshes ``<traces-dir>/registry.json``
so ``loop-monitor serve --traces-dir <dir> --registry <dir>/registry.json``
shows live, dated traces instead of demo fallback.

Idempotent per day: the trace_id is ``daily-YYYYMMDD``, and if that id is
already in the day's file the run appends nothing — a cron retry or a
double-fire never duplicates the chain.

    python scripts/daily_traces.py --traces-dir ./traces
    # cron, daily 06:00:
    # 0 6 * * * cd /path/to/loop-monitor && python scripts/daily_traces.py --traces-dir ./traces
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any


def _load_demo() -> ModuleType:
    """Import examples/e2e_demo.py by path (examples/ is not a package)."""
    demo_path = Path(__file__).resolve().parent.parent / "examples" / "e2e_demo.py"
    spec = importlib.util.spec_from_file_location("e2e_demo", demo_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def append_daily_traces(
    traces_dir: str | Path,
    day: date | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append today's chain to ``<traces_dir>/YYYY-MM-DD.jsonl``.

    Returns a summary dict; ``appended`` is False when today's chain was
    already present (idempotent re-run).
    """
    demo = _load_demo()
    moment = now or datetime.now(UTC)
    run_day = day or moment.date()
    trace_id = f"daily-{run_day:%Y%m%d}"

    root = Path(traces_dir)
    root.mkdir(parents=True, exist_ok=True)
    day_path = root / f"{run_day.isoformat()}.jsonl"

    existing_ids: set[str] = set()
    if day_path.is_file():
        for line in day_path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                decoded = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(decoded, dict) and isinstance(decoded.get("trace_id"), str):
                existing_ids.add(decoded["trace_id"])

    traces, registry = demo.build_demo_traces(trace_id, now=moment)
    appended = trace_id not in existing_ids
    if appended:
        with day_path.open("a", encoding="utf-8") as handle:
            for trace in traces:
                handle.write(json.dumps(trace) + "\n")

    registry_path = root / "registry.json"
    registry_path.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")

    return {
        "trace_id": trace_id,
        "date": run_day.isoformat(),
        "traces_path": str(day_path),
        "registry_path": str(registry_path),
        "appended": appended,
        "events": [trace["event"] for trace in traces] if appended else [],
        "active_version": registry["active_version"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Append today's Loop trace chain (cron-safe).")
    parser.add_argument("--traces-dir", default="traces", help="directory for dated JSONL")
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (default: today, UTC)")
    args = parser.parse_args(argv)

    day = date.fromisoformat(args.date) if args.date else None
    summary = append_daily_traces(args.traces_dir, day=day)
    if summary["appended"]:
        print(
            f"{summary['date']}: appended {len(summary['events'])} traces "
            f"({summary['trace_id']}) to {summary['traces_path']}"
        )
    else:
        print(f"{summary['date']}: {summary['trace_id']} already present, nothing appended")
    print(f"registry: {summary['registry_path']} (active {summary['active_version']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
