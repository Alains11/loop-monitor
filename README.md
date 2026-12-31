# loop-monitor

**The single dashboard for The Loop** — AI that operates, verifies itself, and improves under governance.

The six suite repos each have their own surface. This is the one pane over all of them: it reads the shared trace contract every repo emits, plus the Govern model registry, and renders Operate / Verify / Govern status, severity, findings, audit/promotion events, and the active model — with an owner-only chat that answers from the same snapshot.

Stdlib-only Python, local-first, zero dependencies. Binds `127.0.0.1:8090` by default.

## The suite it monitors

| Pillar | Repos | What shows up here |
| :--- | :--- | :--- |
| **Operate** | `ai-email-admin-agent`, `ai-stock-earnings-agent`, `ai-travel-card-agent` | Action traces: triage, digests, points checks |
| **Verify** | `ai-qa-website-tester` (`:8081`), `ai-qa-app-tester` (`:8082`) | `finding.reported` traces, severity, regression triggers |
| **Improve & Govern** | `ai-model-retrain-pipeline` (`:8080`) | `traces.ingested`, `model.promoted` / `model.rolled_back`, registry active model |

## How traces feed in

Every suite repo appends JSONL traces with one shared schema:

```json
{"trace_id": "…", "repo": "ai-qa-website-tester", "pillar": "verify",
 "event": "finding.reported", "severity": "warning",
 "payload": {"category": "accessibility", "title": "Missing alt text"},
 "timestamp": "2026-12-31T04:00:00Z"}
```

Point the monitor at a directory of those files (searched recursively for `*.jsonl`, so per-repo logs can live in subfolders), or at a single log file:

```bash
loop-monitor serve --traces-dir ./traces --registry ./registry.json
# or read the Govern registry API live:
loop-monitor serve --traces-dir ./traces \
  --registry http://127.0.0.1:8080/api/registry/active
```

Reading is tolerant by design: malformed lines are skipped and counted, missing fields get defaults, unknown pillars still show up. A dashboard must never go blank because one repo wrote a sloppy line. With no trace files at all, it renders clearly-flagged demo data so the shape of The Loop is visible on a fresh install.

## Registry

`--registry` accepts the on-disk ledger JSON from `ai-model-retrain-pipeline`, or its loopback API (`/api/registry/active`, `/api/registry/models`). Sensitive fields (adapter paths, dataset hashes, hyperparameters) are stripped before display. Unreadable/missing registry falls back to labelled demo data with the reason shown.

## Owner chat

`POST /api/chat {"question": "how many errors?"}` — deterministic answers from the snapshot (totals, pillars, repos, severity, findings, active model, audit, latest activity). No model calls, no external services. **Loopback-only**: non-loopback clients get 403 even if the dashboard is bound wider.

`GET /api/snapshot` returns the full snapshot JSON; `GET /api/health` is a liveness check.

## CLI

```bash
pip install -e ".[dev]"
loop-monitor serve [--traces-dir DIR] [--registry FILE_OR_URL] [--host H] [--port 8090]
loop-monitor snapshot [--traces-dir DIR] [--registry FILE_OR_URL]   # JSON to stdout
```

## Architecture

```text
loop_monitor/
├── traces.py     # tolerant JSONL trace-contract reader
├── aggregate.py  # traces + registry -> snapshot (counts, latest, findings, audit, demo)
├── registry.py   # registry file/URL client with demo fallback + sanitizing
├── chat.py       # deterministic snapshot Q&A
├── dashboard.py  # stdlib http.server dashboard + loopback-only chat API
└── cli.py        # loop-monitor serve | snapshot
```

## Quality

```bash
ruff check . && ruff format --check . && mypy loop_monitor && pytest
```

## License

MIT
