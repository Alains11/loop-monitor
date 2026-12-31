"""``loop-monitor`` CLI: serve, snapshot, users, billing.

loop-monitor serve --traces-dir ./traces --registry ./registry.json
loop-monitor serve --registry http://127.0.0.1:8080/api/registry/active
loop-monitor snapshot --traces-dir ./traces
loop-monitor users add alice --role owner --users-file ./users.json
loop-monitor users list --users-file ./users.json
loop-monitor users remove alice --users-file ./users.json
loop-monitor billing --traces-dir ./traces --plan pro

The users file may also come from ``LOOP_USERS_FILE``; the plan from
``LOOP_PLAN``. Adding a user prints its token exactly once — only the
SHA-256 hash is stored (see ``loop_monitor.auth``).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from loop_monitor.aggregate import collect_snapshot, demo_traces
from loop_monitor.auth import ROLES, load_user_store, resolve_users_file
from loop_monitor.billing import PLANS, billing_status, get_plan, stripe_checkout_stub
from loop_monitor.dashboard import DEFAULT_HOST, DEFAULT_PORT, serve
from loop_monitor.traces import read_traces_dir


def _add_users_file(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--users-file",
        default=None,
        help="JSON user store (or set LOOP_USERS_FILE); enables token auth",
    )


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
    _add_users_file(serve_parser)
    serve_parser.add_argument(
        "--plan", default=None, choices=sorted(PLANS), help="Billing plan (or LOOP_PLAN)"
    )

    snapshot_parser = sub.add_parser("snapshot", help="Print the snapshot as JSON and exit")
    snapshot_parser.add_argument("--traces-dir", default=None)
    snapshot_parser.add_argument("--registry", default=None)

    users_parser = sub.add_parser("users", help="Manage dashboard users (token auth)")
    users_sub = users_parser.add_subparsers(dest="users_command", required=True)
    add_parser = users_sub.add_parser("add", help="Add a user; prints the token once")
    add_parser.add_argument("name")
    add_parser.add_argument("--role", default="viewer", choices=list(ROLES))
    _add_users_file(add_parser)
    list_parser = users_sub.add_parser("list", help="List users (never shows tokens/hashes)")
    _add_users_file(list_parser)
    remove_parser = users_sub.add_parser("remove", help="Remove a user")
    remove_parser.add_argument("name")
    _add_users_file(remove_parser)

    billing_parser = sub.add_parser("billing", help="Usage vs plan entitlements as JSON")
    billing_parser.add_argument("--traces-dir", default=None)
    billing_parser.add_argument("--plan", default=None, choices=sorted(PLANS))
    billing_parser.add_argument("--month", default=None, help="YYYY-MM (default: latest in traces)")
    billing_parser.add_argument("--plugins", type=int, default=0)
    _add_users_file(billing_parser)
    billing_parser.add_argument(
        "--checkout",
        action="store_true",
        help="Also print the Stripe checkout stub result (no charge is made)",
    )
    billing_parser.add_argument("--success-url", default="http://127.0.0.1:8090/?billing=success")
    billing_parser.add_argument("--cancel-url", default="http://127.0.0.1:8090/?billing=cancel")
    return parser


def _users_path(args: argparse.Namespace) -> Path:
    path = resolve_users_file(getattr(args, "users_file", None))
    if path is None:
        raise ValueError("no users file: pass --users-file or set LOOP_USERS_FILE")
    return path


def _run_users(args: argparse.Namespace) -> int:
    store = load_user_store(_users_path(args))
    if args.users_command == "add":
        token = store.add_user(args.name, args.role)
        print(f"added user {args.name} (role {args.role})")
        print(f"token (shown once, store it now): {token}")
        return 0
    if args.users_command == "list":
        if not store.users:
            print("no users configured (loopback-only mode)")
        for user in store.users:
            print(f"{user.name}\t{user.role}\t{user.created_at}")
        return 0
    if store.remove_user(args.name):
        print(f"removed user {args.name}")
        return 0
    print(f"error: no such user {args.name!r}", file=sys.stderr)
    return 1


def _run_billing(args: argparse.Namespace) -> int:
    plan = get_plan(args.plan)
    if args.traces_dir:
        traces = read_traces_dir(args.traces_dir).traces or demo_traces()
    else:
        traces = demo_traces()
    users = 0
    users_path = resolve_users_file(args.users_file)
    if users_path is not None:
        users = len(load_user_store(users_path).users)
    status = billing_status(traces, plan, month=args.month, users=users, plugins=args.plugins)
    if args.checkout:
        status["checkout"] = stripe_checkout_stub(plan.name, args.success_url, args.cancel_url)
    json.dump(status, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "snapshot":
            snapshot = collect_snapshot(args.traces_dir, args.registry)
            json.dump(snapshot, sys.stdout, indent=2)
            sys.stdout.write("\n")
            return 0
        if args.command == "users":
            return _run_users(args)
        if args.command == "billing":
            return _run_billing(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    serve(
        traces_dir=args.traces_dir,
        registry_source=args.registry,
        host=args.host,
        port=args.port,
        users_file=args.users_file,
        plan=args.plan,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
