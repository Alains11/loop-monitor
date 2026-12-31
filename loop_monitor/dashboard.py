"""Stdlib dashboard for The Loop suite on 127.0.0.1:8090.

One page, server-rendered from the snapshot: Operate / Verify / Govern
panels, severity counts, recent traces, findings, audit events, and the
registry's active model. Demo data renders (clearly flagged) when no
trace files exist yet.

Owner chat (``POST /api/chat``) is loopback-only when no users are
configured: non-loopback clients get 403 even if the server was bound
wider. With users configured (see ``loop_monitor.auth``) dashboard/API
require a bearer token, chat needs editor+, and ``GET /api/billing``
(owner-only with auth, loopback-only without) reports usage vs plan.
``GET /api/snapshot`` returns the same snapshot as JSON; ``GET
/api/health`` is an open liveness check.
"""

from __future__ import annotations

import html
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from loop_monitor.aggregate import collect_snapshot, demo_traces
from loop_monitor.auth import UserStore, check_access, load_user_store, resolve_users_file
from loop_monitor.billing import billing_status, get_plan
from loop_monitor.chat import answer_question
from loop_monitor.traces import read_traces_dir

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8090
MAX_BODY_BYTES = 64 * 1024

PILLAR_LABELS = {
    "operate": "Operate — agents that do work",
    "verify": "Verify — QA that can't run wild",
    "govern": "Improve & Govern — evidence becomes better models",
}


def is_loopback_client(client_address: object) -> bool:
    """True only for a loopback client address (127.0.0.1 or ::1)."""
    if isinstance(client_address, tuple) and client_address:
        host = str(client_address[0])
        return host == "::1" or host.startswith("127.")
    return False


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _trace_rows(traces: list[dict[str, Any]]) -> str:
    if not traces:
        return '<p class="empty">None yet.</p>'
    rows = "".join(
        "<tr>"
        f"<td>{_esc(t['timestamp'])}</td>"
        f"<td>{_esc(t['repo'])}</td>"
        f"<td>{_esc(t['event'])}</td>"
        f'<td><span class="sev sev-{_esc(t["severity"])}">{_esc(t["severity"])}</span></td>'
        "</tr>"
        for t in traces
    )
    head = "<tr><th>Time</th><th>Repo</th><th>Event</th><th>Severity</th></tr>"
    return f"<table><thead>{head}</thead><tbody>{rows}</tbody></table>"


def render_dashboard(snapshot: dict[str, Any]) -> str:
    """Render the full dashboard page from a snapshot."""
    by_pillar = snapshot.get("by_pillar") or {}
    by_repo = snapshot.get("by_repo") or {}
    by_severity = snapshot.get("by_severity") or {}
    latest = snapshot.get("latest_per_repo") or {}
    registry = snapshot.get("registry") or {}
    active = registry.get("active_model") or {}

    pillar_panels = ""
    for pillar, label in PILLAR_LABELS.items():
        repos = [r for r in by_repo if (latest.get(r) or {}).get("pillar") == pillar]
        repo_lines = (
            "".join(
                f"<li>{_esc(repo)} — {by_repo[repo]} trace(s), latest "
                f"{_esc((latest.get(repo) or {}).get('event', '—'))}</li>"
                for repo in repos
            )
            or '<li class="empty">No traces yet.</li>'
        )
        pillar_panels += (
            f'<section class="panel"><h2>{_esc(label)}</h2>'
            f'<p class="big">{by_pillar.get(pillar, 0)}</p><ul>{repo_lines}</ul></section>'
        )

    severity_line = " · ".join(f"{name}: {count}" for name, count in by_severity.items())
    demo_banner = (
        '<p class="demo">Demo data — point <code>--traces-dir</code> at suite '
        "trace JSONL files to go live.</p>"
        if snapshot.get("demo")
        else ""
    )
    registry_error = (
        f'<p class="empty">Registry fallback: {_esc(registry["error"])}</p>'
        if registry.get("error")
        else ""
    )
    metrics = active.get("eval_metrics") or {}
    score = f" · eval score {_esc(metrics['score'])}" if "score" in metrics else ""

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Loop — Monitor</title>
<style>
body{{font-family:system-ui,sans-serif;margin:2rem;background:#0f1115;color:#e8eaf0}}
h1{{margin-bottom:.25rem}} .sub{{color:#9aa3b2}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:1rem}}
.panel{{background:#171b22;border:1px solid #262c38;border-radius:12px;padding:1rem}}
.big{{font-size:2.2rem;font-weight:700;margin:.25rem 0}}
table{{width:100%;border-collapse:collapse;font-size:.9rem}}
td,th{{text-align:left;padding:.35rem .5rem;border-bottom:1px solid #262c38}}
.sev-error,.sev-critical{{color:#ff7b72}} .sev-warning{{color:#e3b341}}
.demo{{background:#3a2f10;border:1px solid #e3b341;border-radius:8px;padding:.6rem 1rem}}
.empty{{color:#9aa3b2}}
#chat{{position:fixed;right:1rem;bottom:1rem;width:min(360px,90vw);background:#171b22;
border:1px solid #262c38;border-radius:12px;padding:1rem}}
#chat-log{{max-height:240px;overflow:auto;font-size:.9rem;margin-bottom:.5rem}}
#chat input{{width:70%}} button{{cursor:pointer}}
</style></head><body>
<h1>The Loop — Monitor</h1>
<p class="sub">AI that operates, verifies itself, and improves under governance ·
{snapshot["total_traces"]} trace(s) · generated {_esc(snapshot["generated_at"])}</p>
{demo_banner}
<div class="grid">{pillar_panels}
<section class="panel"><h2>Registry — active model</h2>
<p class="big">{_esc(active.get("version", "none"))}</p>
<p>base {_esc(active.get("base_model", "—"))} · status {_esc(active.get("status", "—"))}{score}<br>
source: {_esc(registry.get("source", "unknown"))} · {len(registry.get("models") or [])} model(s)</p>
{registry_error}</section>
<section class="panel"><h2>Severity</h2><p>{_esc(severity_line)}</p>
<p>{snapshot.get("findings_total", 0)} finding(s) · {snapshot.get("audit_total", 0)} audit event(s)
· {snapshot.get("skipped_lines", 0)} skipped line(s)</p></section>
</div>
<section class="panel"><h2>Recent traces</h2>{_trace_rows(snapshot.get("recent") or [])}</section>
<section class="panel"><h2>Findings</h2>{_trace_rows(snapshot.get("findings") or [])}</section>
<section class="panel"><h2>Audit / promotion events</h2>
{_trace_rows(snapshot.get("audit_events") or [])}</section>
<div id="chat"><strong>Ask the monitor</strong><div id="chat-log"></div>
<input id="chat-input" placeholder="e.g. how many errors?">
<button id="chat-send">Ask</button></div>
<script>
const log=document.getElementById('chat-log'),input=document.getElementById('chat-input');
function add(text){{const d=document.createElement('div');d.textContent=text;log.appendChild(d);}}
async function ask(){{const q=input.value.trim();if(!q)return;add('You: '+q);input.value='';
const headers={{'Content-Type':'application/json'}};
const token=localStorage.getItem('loop-token');
if(token)headers['Authorization']='Bearer '+token;
try{{const r=await fetch('/api/chat',{{method:'POST',headers:headers,
body:JSON.stringify({{question:q}})}});const data=await r.json();
if(r.status===401||r.status===403){{const t=prompt('Loop user token (editor or owner):');
if(t){{localStorage.setItem('loop-token',t);add('Monitor: token saved — ask again.');}}}}
add('Monitor: '+(data.answer||data.error||'no answer'));}}
catch(e){{add('Monitor: request failed');}}}}
document.getElementById('chat-send').addEventListener('click',ask);
input.addEventListener('keydown',e=>{{if(e.key==='Enter')ask();}});
</script>
</body></html>"""


def make_handler(
    traces_dir: str | Path | None = None,
    registry_source: str | Path | None = None,
    users_file: str | Path | None = None,
    user_store: UserStore | None = None,
    plan: str | None = None,
) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to the given sources.

    Auth: ``user_store`` wins; else the store at ``users_file`` (or
    ``LOOP_USERS_FILE``) is re-read per request so CLI add/remove takes
    effect without a restart. No users configured = original loopback
    behaviour (see ``loop_monitor.auth``).
    """
    resolved_users_file = resolve_users_file(users_file) if user_store is None else None

    def current_store() -> UserStore:
        if user_store is not None:
            return user_store
        return load_user_store(resolved_users_file)

    def current_traces() -> list[dict[str, Any]]:
        if traces_dir is None:
            return demo_traces()
        result = read_traces_dir(traces_dir)
        return result.traces or demo_traces()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

        def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

        def _authorize(self, permission: str) -> UserStore | None:
            """Store when access is allowed; sends 401/403/500 and returns None."""
            try:
                store = current_store()
            except ValueError as exc:  # corrupt users file: fail closed
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": f"auth misconfigured: {exc}"},
                )
                return None
            result = check_access(
                store,
                self.headers,
                permission,
                is_loopback=is_loopback_client(self.client_address),
            )
            if result.allowed:
                return store
            body = json.dumps({"error": result.error}).encode("utf-8")
            self.send_response(result.status)
            self.send_header("Content-Type", "application/json")
            if result.status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return None

        def do_GET(self) -> None:  # noqa: N802
            route = self.path.split("?", 1)[0]
            if route == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "ok"})
            elif route == "/":
                if self._authorize("read") is None:
                    return
                snapshot = collect_snapshot(traces_dir, registry_source)
                page = render_dashboard(snapshot).encode("utf-8")
                self._send(HTTPStatus.OK, page, "text/html; charset=utf-8")
            elif route == "/api/snapshot":
                if self._authorize("read") is None:
                    return
                self._send_json(HTTPStatus.OK, collect_snapshot(traces_dir, registry_source))
            elif route == "/api/billing":
                store = self._authorize("billing")
                if store is None:
                    return
                try:
                    status = billing_status(
                        current_traces(), get_plan(plan), users=len(store.users)
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, status)
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found", "path": route})

        def do_POST(self) -> None:  # noqa: N802
            route = self.path.split("?", 1)[0]
            if route != "/api/chat":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found", "path": route})
                return
            # No users: loopback-only owner chat. Users configured:
            # editor+ token required (viewer gets 403).
            if self._authorize("chat") is None:
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length > MAX_BODY_BYTES:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body too large"})
                return
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected JSON body"})
                return
            question = body.get("question") if isinstance(body, dict) else None
            if not isinstance(question, str) or not question.strip():
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Expected JSON with a 'question' string"},
                )
                return
            snapshot = collect_snapshot(traces_dir, registry_source)
            self._send_json(
                HTTPStatus.OK,
                {"answer": answer_question(question, snapshot), "snapshot": snapshot},
            )

    return Handler


def serve(
    traces_dir: str | Path | None = None,
    registry_source: str | Path | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    users_file: str | Path | None = None,
    plan: str | None = None,
) -> None:
    """Serve the dashboard until interrupted (blocking)."""
    handler = make_handler(traces_dir, registry_source, users_file=users_file, plan=plan)
    server = ThreadingHTTPServer((host, port), handler)
    print(f"The Loop monitor on http://{host}:{port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
