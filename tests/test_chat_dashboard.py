"""Chat answers, dashboard rendering, HTTP round-trip, loopback gate."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from loop_monitor.aggregate import build_snapshot, collect_snapshot
from loop_monitor.chat import answer_question
from loop_monitor.dashboard import is_loopback_client, make_handler, render_dashboard
from loop_monitor.registry import load_registry


def _snapshot() -> dict[str, Any]:
    traces = [
        {
            "trace_id": "1",
            "repo": "ai-email-admin-agent",
            "pillar": "operate",
            "event": "inbox.triaged",
            "severity": "info",
            "payload": {},
            "timestamp": "2026-12-31T01:00:00Z",
        },
        {
            "trace_id": "2",
            "repo": "ai-qa-app-tester",
            "pillar": "verify",
            "event": "finding.reported",
            "severity": "error",
            "payload": {"title": "Crash on launch"},
            "timestamp": "2026-12-31T02:00:00Z",
        },
        {
            "trace_id": "3",
            "repo": "ai-model-retrain-pipeline",
            "pillar": "govern",
            "event": "model.promoted",
            "severity": "info",
            "payload": {"version": "demo-v1"},
            "timestamp": "2026-12-31T03:00:00Z",
        },
    ]
    return build_snapshot(traces, load_registry(None))


def test_chat_total_and_pillars() -> None:
    snapshot = _snapshot()
    assert "3 trace(s)" in answer_question("how many traces total?", snapshot)
    assert "Verify: 1" in answer_question("verify pillar?", snapshot)
    assert "operate: 1" in answer_question("by pillar", snapshot)


def test_chat_severity_and_findings() -> None:
    snapshot = _snapshot()
    assert "1 error trace(s)" in answer_question("how many errors?", snapshot)
    answer = answer_question("any findings?", snapshot)
    assert "1 finding(s)" in answer
    assert "Crash on launch" in answer


def test_chat_registry_and_audit() -> None:
    snapshot = _snapshot()
    assert "demo-v1" in answer_question("what is the active model?", snapshot)
    answer = answer_question("latest promotion audit?", snapshot)
    assert "model.promoted" in answer


def test_chat_repo_and_latest_and_help() -> None:
    snapshot = _snapshot()
    assert "ai-email-admin-agent: 1" in answer_question("email repo status", snapshot)
    assert "model.promoted" in answer_question("what happened latest?", snapshot)
    assert "Ask me about" in answer_question("help", snapshot)
    assert "don't have an answer" in answer_question("xyzzy plugh", snapshot)


def test_render_dashboard_panels_and_escaping() -> None:
    snapshot = _snapshot()
    snapshot["recent"][0]["repo"] = "<script>alert(1)</script>"
    page = render_dashboard(snapshot)
    assert "Operate" in page and "Verify" in page and "Govern" in page
    assert "demo-v1" in page
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_render_demo_banner() -> None:
    page = render_dashboard(collect_snapshot(None, None))
    assert "Demo data" in page


def test_is_loopback_client() -> None:
    assert is_loopback_client(("127.0.0.1", 1234))
    assert is_loopback_client(("127.5.0.9", 1234))
    assert is_loopback_client(("::1", 1234, 0, 0))
    assert not is_loopback_client(("192.168.1.10", 1234))
    assert not is_loopback_client(("10.0.0.5", 1234))
    assert not is_loopback_client(None)
    assert not is_loopback_client("127.0.0.1")


class _Server:
    def __init__(self, traces_dir: Path | None = None) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(traces_dir, None))
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _Server:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def get(self, path: str) -> tuple[int, str]:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8")

    def post(self, path: str, payload: Any) -> tuple[int, dict[str, Any]]:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))


def test_http_dashboard_and_snapshot() -> None:
    with _Server() as server:
        status, page = server.get("/")
        assert status == 200
        assert "The Loop" in page
        status, body = server.get("/api/snapshot")
        assert status == 200
        snapshot = json.loads(body)
        assert snapshot["demo"] is True
        assert snapshot["total_traces"] > 0
        status, _ = server.get("/nope")
        assert status == 404


def test_http_chat_round_trip_and_validation() -> None:
    with _Server() as server:
        status, body = server.post("/api/chat", {"question": "how many traces?"})
        assert status == 200
        assert "trace(s)" in body["answer"]
        assert body["snapshot"]["demo"] is True
        status, _ = server.post("/api/chat", {"question": "  "})
        assert status == 400
        status, _ = server.post("/api/other", {"question": "hi"})
        assert status == 404
