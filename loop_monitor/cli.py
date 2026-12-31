"""``loop-monitor`` CLI: serve the dashboard or print a snapshot.

loop-monitor serve --traces-dir ./traces --registry ./registry.json
loop-monitor serve --registry http://127.0.0.1:8080/api/registry/active
loop-monitor snapshot --traces-dir ./traces
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from loop_monitor.aggregate import collect_snapshot
from loop_monitor.dashboard import DEFAULT_HOST, DEFAULT_PORT, serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loop-monitor",
        description="Single dashboard for The Loop suite (Operate / Verify / Govern).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve_parser = sub.add_parser("serve", help="Serve the dashboard (default 127.0.0.1:8090)")
    serve_parser.add_argument(
        "--traces-dir",
        default=None,
        help="Directory of suite trace *.jsonl files (or one .jsonl file)",
    )
    serve_parser.add_argument(
        "--registry",
        default=None,
        help="Registry JSON file path or http(s) URL (Govern registry API)",
    )
    serve_parser.add_argument("--host", default=DEFAULT_HOST)
    serve_parser.add_argument("--port", type=int, default=DEFAULT_PORT)

    snapshot_parser = sub.add_parser("snapshot", help="Print the snapshot as JSON and exit")
    snapshot_parser.add_argument("--traces-dir", default=None)
    snapshot_parser.add_argument("--registry", default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "snapshot":
        snapshot = collect_snapshot(args.traces_dir, args.registry)
        json.dump(snapshot, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0
    serve(
        traces_dir=args.traces_dir,
        registry_source=args.registry,
        host=args.host,
        port=args.port,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
