# Hosted demo (static)

`index.html` is a self-contained static snapshot of the Loop monitor
dashboard — pillar panels, recent traces, findings, audit events, and the
registry's active model — rendered from the end-to-end demo chain in
`examples/e2e_demo.py` (one `trace_id`: Verify finding → Govern ingest /
eval gate / promotion → Operate action). It is clearly labelled **DEMO**,
has no external assets/CDN and no live chat, and the finding payload is
PII-scrubbed before publishing. `demo-data.json` holds the scrubbed
traces + registry + snapshot behind the page.

Regenerate after demo/renderer changes (deterministic output):

```bash
python scripts/build_demo_site.py   # writes docs/index.html + docs/demo-data.json
```

## Enabling GitHub Pages (manual, not done by the build)

Hosting is **not** enabled by this repo content alone. To publish:

1. GitHub repo → **Settings → Pages**
2. **Build and deployment → Source:** Deploy from a branch
3. **Branch:** `main`, folder **`/docs`**, then Save.

The demo then serves at `https://<owner>.github.io/loop-monitor/`
(custom domain optional, under the same Pages settings). Decide the
domain before sharing the link; until Pages is enabled, opening
`docs/index.html` locally shows the same page.
