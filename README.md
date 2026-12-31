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

## End-to-end demo

One chain, five traces, a single `trace_id` threaded throughout:

```text
Verify   finding.reported   QA finding (payload contains PII)
Govern   traces.ingested    payload PII-scrubbed before storage
Govern   eval.gate_passed   candidate clears the eval gate
Govern   model.promoted     promoted in the registry ledger
Operate  action.completed   agent acts using the promoted model
```

```bash
python examples/e2e_demo.py --out /tmp/loop-demo
loop-monitor serve --traces-dir /tmp/loop-demo --registry /tmp/loop-demo/registry.json
```

The demo writes `traces.jsonl` + `registry.json`, then reads them back
through the monitor's own snapshot path and asserts every pillar is
present and the promoted model is active — it proves the loop, not just
the files.

## Daily trace flow

`scripts/daily_traces.py` appends one dated chain per day for cron, so the
dashboard shows live traces instead of demo fallback:

```bash
python scripts/daily_traces.py --traces-dir ./traces
# cron, daily 06:00:
# 0 6 * * * cd /path/to/loop-monitor && python scripts/daily_traces.py --traces-dir ./traces
loop-monitor serve --traces-dir ./traces --registry ./traces/registry.json
```

Each run appends to `traces/YYYY-MM-DD.jsonl` (searched recursively by the
monitor) and refreshes `traces/registry.json`. It is idempotent per day —
the `daily-YYYYMMDD` trace_id is appended once, so a cron retry never
duplicates the chain. Swap the demo chain for real agent runs by having
each suite repo append its own traces to the same directory.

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
