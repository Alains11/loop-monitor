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

## Hosted demo (static)

`docs/` holds a GitHub-Pages-ready static demo: a self-contained
`docs/index.html` (no external assets/CDN, no live chat, clearly labelled
DEMO) rendering the end-to-end demo chain — pillar panels, recent traces,
findings, registry — plus `docs/demo-data.json` with the scrubbed traces
behind it. Regenerate deterministically with:

```bash
python scripts/build_demo_site.py
```

Hosting is not enabled by the build. To publish: repo **Settings → Pages →
Deploy from a branch → `main` / `/docs`** (see `docs/README.md`); a custom
domain is optional and set in the same place.

## Registry

`--registry` accepts the on-disk ledger JSON from `ai-model-retrain-pipeline`, or its loopback API (`/api/registry/active`, `/api/registry/models`). Sensitive fields (adapter paths, dataset hashes, hyperparameters) are stripped before display. Unreadable/missing registry falls back to labelled demo data with the reason shown.

## Multi-user auth

Optional and loopback-safe by default. **No users configured** = original
behaviour: dashboard readable, chat/billing loopback-only. Configure users
and the dashboard/API require a token (`Authorization: Bearer <token>` or
`X-Loop-Token`), with roles **viewer** (read), **editor** (read + chat),
**owner** (read + chat + user admin + billing). Non-loopback clients
without a valid token get 403, loopback without one gets 401, an
insufficient role gets 403; `GET /api/health` stays open (no data).

```bash
loop-monitor users add alice --role owner --users-file ./users.json
# prints the token once — only its SHA-256 hash is stored
loop-monitor users list --users-file ./users.json
loop-monitor users remove alice --users-file ./users.json
loop-monitor serve --traces-dir ./traces --users-file ./users.json
# or set LOOP_USERS_FILE instead of --users-file
```

Threat notes: tokens are `secrets`-generated, stored only as SHA-256
hashes, compared with `hmac.compare_digest`; no passwords, no
sessions/cookies (header tokens only, so a browser navigation cannot carry
one — front it with a reverse proxy that injects the header, or use an API
client; the dashboard chat prompts for a token and keeps it in
`localStorage`). Keep `users.json` out of git and `chmod 600`. A bearer
token over plain HTTP is a cleartext shared secret: expose beyond loopback
only behind TLS or an SSH tunnel. A corrupt users file fails closed (500)
rather than falling back to open access.

## Billing

Plans/entitlements model with usage metering from the traces themselves —
pricing is **TBD** and nothing can charge yet. Plans `free` / `pro` /
`team` cap traces per month, users, plugins, and retention days (`team`
traces/plugins unlimited). Select with `--plan` or `LOOP_PLAN`.

```bash
loop-monitor billing --traces-dir ./traces --plan pro   # usage vs plan, JSON
loop-monitor billing --plan pro --checkout              # + Stripe stub result
```

`GET /api/billing` returns the same status (owner-only when users are
configured, loopback-only otherwise): plan, month, usage per
repo/pillar/month, and the entitlement verdict. The Stripe checkout stub
builds the Checkout Session payload a real integration would POST, reading
`STRIPE_SECRET_KEY` and `STRIPE_PRICE_PRO` / `STRIPE_PRICE_TEAM` from the
environment only; unconfigured it returns a clear `configured: false`
result. It makes no network call and no charge, and never echoes the
secret. Going live needs pricing, Stripe products/price IDs, and keys.

## Owner chat

`POST /api/chat {"question": "how many errors?"}` — deterministic answers from the snapshot (totals, pillars, repos, severity, findings, active model, audit, latest activity). No model calls, no external services. **Loopback-only**: non-loopback clients get 403 even if the dashboard is bound wider.

`GET /api/snapshot` returns the full snapshot JSON; `GET /api/health` is a liveness check; `GET /api/billing` is usage vs plan (see Billing). With users configured, chat requires an editor-or-owner token instead of loopback.

## CLI

```bash
pip install -e ".[dev]"
loop-monitor serve [--traces-dir DIR] [--registry FILE_OR_URL] [--host H] [--port 8090]
                   [--users-file FILE] [--plan free|pro|team]
loop-monitor snapshot [--traces-dir DIR] [--registry FILE_OR_URL]   # JSON to stdout
loop-monitor users add NAME [--role viewer|editor|owner] --users-file FILE
loop-monitor users list|remove NAME --users-file FILE
loop-monitor billing [--traces-dir DIR] [--plan PLAN] [--month YYYY-MM] [--checkout]
```

## Architecture

```text
loop_monitor/
├── traces.py     # tolerant JSONL trace-contract reader
├── aggregate.py  # traces + registry -> snapshot (counts, latest, findings, audit, demo)
├── registry.py   # registry file/URL client with demo fallback + sanitizing
├── chat.py       # deterministic snapshot Q&A
├── auth.py       # users, roles, hashed bearer tokens, permission matrix
├── billing.py    # plans/entitlements, usage metering, Stripe checkout stub
├── dashboard.py  # stdlib http.server dashboard + chat/billing APIs
└── cli.py        # loop-monitor serve | snapshot | users | billing
```

## Quality

```bash
ruff check . && ruff format --check . && mypy loop_monitor && pytest
```

## License

MIT
