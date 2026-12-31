"""Hosted static demo site generator + committed docs/ output."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "build_demo_site", ROOT / "scripts" / "build_demo_site.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


site = _load()


def test_generator_output_has_demo_traces_and_all_pillars(tmp_path: Path) -> None:
    summary = site.build_demo_site(tmp_path / "docs")
    assert summary["by_pillar"] == {"operate": 1, "verify": 1, "govern": 3}
    page = (tmp_path / "docs" / "index.html").read_text(encoding="utf-8")
    for text in ("DEMO", "Operate", "Verify", "Govern", "Recent traces", "Findings"):
        assert text in page
    for event in (
        "finding.reported",
        "traces.ingested",
        "eval.gate_passed",
        "model.promoted",
        "action.completed",
    ):
        assert event in page
    assert "loop-demo-v1" in page  # registry active model
    assert (tmp_path / "docs" / ".nojekyll").is_file()


def test_index_is_self_contained_no_external_assets(tmp_path: Path) -> None:
    site.build_demo_site(tmp_path / "docs")
    page = (tmp_path / "docs" / "index.html").read_text(encoding="utf-8")
    assert "http://" not in page and "https://" not in page
    assert "src=" not in page and "<link" not in page and "cdn" not in page.lower()
    assert "/api/chat" not in page  # no live chat on a static page


def test_demo_data_deterministic_and_scrubbed(tmp_path: Path) -> None:
    site.build_demo_site(tmp_path / "a")
    site.build_demo_site(tmp_path / "b")
    data_a = (tmp_path / "a" / "demo-data.json").read_text(encoding="utf-8")
    data_b = (tmp_path / "b" / "demo-data.json").read_text(encoding="utf-8")
    assert data_a == data_b
    assert (tmp_path / "a" / "index.html").read_text(encoding="utf-8") == (
        tmp_path / "b" / "index.html"
    ).read_text(encoding="utf-8")
    data: dict[str, Any] = json.loads(data_a)
    assert data["demo"] is True and data["trace_id"] == "loop-demo"
    assert len(data["traces"]) == 5
    assert {t["pillar"] for t in data["traces"]} == {"operate", "verify", "govern"}
    assert data["registry"]["active_version"] == "loop-demo-v1"
    assert data["snapshot"]["findings_total"] == 1
    for pii in ("jane.doe@example.com", "555-123-4567", "123-45-6789"):
        assert pii not in data_a


def test_committed_docs_match_generator(tmp_path: Path) -> None:
    site.build_demo_site(tmp_path / "docs")
    for name in ("index.html", "demo-data.json"):
        committed = (ROOT / "docs" / name).read_text(encoding="utf-8")
        generated = (tmp_path / "docs" / name).read_text(encoding="utf-8")
        assert committed == generated, f"docs/{name} stale: run scripts/build_demo_site.py"
    readme = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    assert "Settings" in readme and "Pages" in readme and "/docs" in readme
