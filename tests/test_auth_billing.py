"""Multi-user auth (roles, hashed tokens, handler gates) + billing."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from loop_monitor.auth import (
    UserStore,
    check_access,
    extract_token,
    hash_token,
    load_user_store,
    resolve_users_file,
    role_has_permission,
)
from loop_monitor.billing import (
    billing_status,
    check_entitlements,
    get_plan,
    meter_usage,
    stripe_checkout_stub,
)
from loop_monitor.cli import main
from loop_monitor.dashboard import make_handler


def _store(tmp_path: Path) -> tuple[UserStore, dict[str, str]]:
    store = UserStore(path=tmp_path / "users.json")
    tokens = {role: store.add_user(role + "-user", role) for role in ("viewer", "editor", "owner")}
    return store, tokens


def test_permission_matrix() -> None:
    assert role_has_permission("viewer", "read")
    assert not role_has_permission("viewer", "chat")
    assert not role_has_permission("viewer", "billing")
    assert role_has_permission("editor", "chat")
    assert not role_has_permission("editor", "billing")
    assert not role_has_permission("editor", "user_admin")
    assert role_has_permission("owner", "billing")
    assert role_has_permission("owner", "user_admin")
    assert not role_has_permission("nobody", "read")


def test_tokens_hashed_never_plaintext(tmp_path: Path) -> None:
    store, tokens = _store(tmp_path)
    on_disk = (tmp_path / "users.json").read_text(encoding="utf-8")
    for token in tokens.values():
        assert token not in on_disk
        assert hash_token(token) in on_disk
    reloaded = load_user_store(tmp_path / "users.json")
    assert reloaded.configured
    user = reloaded.authenticate(tokens["owner"])
    assert user is not None and user.role == "owner"
    assert reloaded.authenticate("loop_wrong") is None
    assert reloaded.authenticate(None) is None
    assert all("token_hash" not in u.public_dict() for u in reloaded.users)


def test_add_remove_validation(tmp_path: Path) -> None:
    store, _ = _store(tmp_path)
    with pytest.raises(ValueError, match="already exists"):
        store.add_user("viewer-user", "viewer")
    with pytest.raises(ValueError, match="role must be"):
        store.add_user("new", "admin")
    assert store.remove_user("viewer-user") is True
    assert store.remove_user("viewer-user") is False
    assert load_user_store(tmp_path / "users.json").get("viewer-user") is None


def test_corrupt_users_file_fails_closed(tmp_path: Path) -> None:
    bad = tmp_path / "users.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="could not read users file"):
        load_user_store(bad)
    assert load_user_store(tmp_path / "missing.json").configured is False
    assert load_user_store(None).configured is False


def test_resolve_users_file_env(tmp_path: Path) -> None:
    assert resolve_users_file(None, env={}) is None
    assert resolve_users_file(None, env={"LOOP_USERS_FILE": str(tmp_path / "u.json")}) == (
        tmp_path / "u.json"
    )
    assert resolve_users_file("explicit.json", env={"LOOP_USERS_FILE": "env.json"}) == Path(
        "explicit.json"
    )


def test_extract_token_headers() -> None:
    assert extract_token({"Authorization": "Bearer abc"}) == "abc"
    assert extract_token({"authorization": "bearer abc"}) == "abc"
    assert extract_token({"X-Loop-Token": "xyz"}) == "xyz"
    assert extract_token({"Authorization": "Basic abc"}) is None
    assert extract_token({}) is None


def test_check_access_unconfigured_loopback_rules() -> None:
    empty = UserStore()
    assert check_access(empty, {}, "read", is_loopback=False).allowed
    assert check_access(empty, {}, "chat", is_loopback=True).allowed
    denied = check_access(empty, {}, "chat", is_loopback=False)
    assert not denied.allowed and denied.status == 403
    assert check_access(empty, {}, "billing", is_loopback=True).allowed
    assert check_access(empty, {}, "billing", is_loopback=False).status == 403


def test_check_access_configured(tmp_path: Path) -> None:
    store, tokens = _store(tmp_path)
    # No token: 401 on loopback, 403 off-loopback.
    assert check_access(store, {}, "read", is_loopback=True).status == 401
    assert check_access(store, {}, "read", is_loopback=False).status == 403
    bad = {"Authorization": "Bearer loop_nope"}
    assert check_access(store, bad, "read", is_loopback=True).status == 401
    viewer = {"Authorization": f"Bearer {tokens['viewer']}"}
    assert check_access(store, viewer, "read", is_loopback=False).allowed
    denied = check_access(store, viewer, "chat", is_loopback=False)
    assert not denied.allowed and denied.status == 403
    editor = {"X-Loop-Token": tokens["editor"]}
    assert check_access(store, editor, "chat", is_loopback=False).allowed
    assert check_access(store, editor, "billing", is_loopback=False).status == 403
    owner = {"Authorization": f"Bearer {tokens['owner']}"}
    assert check_access(store, owner, "billing", is_loopback=False).allowed


class _Server:
    def __init__(self, **kwargs: Any) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(**kwargs))
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _Server:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def request(
        self, method: str, path: str, token: str | None = None, payload: Any = None
    ) -> tuple[int, str]:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8")


def test_handler_auth_gates(tmp_path: Path) -> None:
    store, tokens = _store(tmp_path)
    with _Server(user_store=store, plan="pro") as server:
        assert server.request("GET", "/api/health")[0] == 200  # open liveness
        assert server.request("GET", "/")[0] == 401
        assert server.request("GET", "/api/snapshot")[0] == 401
        assert server.request("GET", "/", token="loop_wrong")[0] == 401
        status, page = server.request("GET", "/", token=tokens["viewer"])
        assert status == 200 and "The Loop" in page
        # Viewer cannot chat or see billing; editor chats; owner bills.
        chat = {"question": "how many traces?"}
        assert server.request("POST", "/api/chat", token=tokens["viewer"], payload=chat)[0] == 403
        assert server.request("POST", "/api/chat", payload=chat)[0] == 401
        status, body = server.request("POST", "/api/chat", token=tokens["editor"], payload=chat)
        assert status == 200 and "trace(s)" in json.loads(body)["answer"]
        assert server.request("GET", "/api/billing", token=tokens["editor"])[0] == 403
        status, body = server.request("GET", "/api/billing", token=tokens["owner"])
        assert status == 200
        billing = json.loads(body)
        assert billing["plan"]["name"] == "pro"
        assert billing["users"] == 3
        assert billing["entitlements"]["allowed"] is True


def test_handler_unconfigured_billing_loopback(tmp_path: Path) -> None:
    with _Server() as server:
        status, body = server.request("GET", "/api/billing")
        assert status == 200
        assert json.loads(body)["plan"]["name"] == "free"


def test_users_cli_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    users_file = str(tmp_path / "users.json")
    assert main(["users", "add", "alice", "--role", "owner", "--users-file", users_file]) == 0
    out = capsys.readouterr().out
    assert "token (shown once" in out and "loop_" in out
    token = out.rsplit("loop_", 1)[1].strip()
    assert f"loop_{token}" not in Path(users_file).read_text(encoding="utf-8")
    assert main(["users", "list", "--users-file", users_file]) == 0
    listed = capsys.readouterr().out
    assert "alice" in listed and "owner" in listed and "loop_" not in listed
    assert main(["users", "add", "alice", "--users-file", users_file]) == 1
    capsys.readouterr()
    assert main(["users", "remove", "alice", "--users-file", users_file]) == 0
    assert main(["users", "remove", "alice", "--users-file", users_file]) == 1
    capsys.readouterr()
    assert main(["users", "list"]) == 1  # no file, no env


def _traces() -> list[dict[str, Any]]:
    def trace(repo: str, pillar: str, stamp: str) -> dict[str, Any]:
        return {"repo": repo, "pillar": pillar, "event": "x", "timestamp": stamp}

    return [
        trace("ai-email-admin-agent", "operate", "2026-12-01T00:00:00Z"),
        trace("ai-email-admin-agent", "operate", "2026-12-15T00:00:00Z"),
        trace("ai-qa-app-tester", "verify", "2026-12-20T00:00:00Z"),
        trace("ai-qa-app-tester", "verify", "2027-01-05T00:00:00Z"),
    ]


def test_meter_usage_per_repo_pillar_month() -> None:
    usage = meter_usage(_traces(), month="2026-12")
    assert usage["total_traces"] == 3
    assert usage["by_repo"] == {"ai-email-admin-agent": 2, "ai-qa-app-tester": 1}
    assert usage["by_pillar"] == {"operate": 2, "verify": 1}
    assert usage["by_month"] == {"2026-12": 3, "2027-01": 1}
    assert meter_usage(_traces())["total_traces"] == 4


def test_entitlements_allowed_and_over() -> None:
    free = get_plan("free")
    ok = check_entitlements(free, traces_this_month=10, users=1, plugins=2)
    assert ok["allowed"] is True
    over = check_entitlements(free, traces_this_month=1001, users=3, plugins=99)
    assert over["allowed"] is False
    assert len(over["reasons"]) == 3
    assert any("traces_per_month" in r for r in over["reasons"])
    team = get_plan("team")
    unlimited = check_entitlements(team, traces_this_month=10**9, users=50, plugins=10**6)
    assert unlimited["allowed"] is True
    with pytest.raises(ValueError, match="unknown plan"):
        get_plan("enterprise", env={})
    assert get_plan(None, env={"LOOP_PLAN": "pro"}).name == "pro"
    assert get_plan(None, env={}).name == "free"


def test_billing_status_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    status = billing_status(_traces(), get_plan("free"), users=1)
    assert status["month"] == "2027-01"  # latest month present
    assert status["usage"]["total_traces"] == 1
    assert status["plan"]["pricing"] == "TBD"
    assert main(["billing", "--plan", "pro", "--checkout"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["plan"]["name"] == "pro"
    assert printed["checkout"]["configured"] is False


def test_stripe_stub_not_configured_and_payload() -> None:
    stub = stripe_checkout_stub("pro", "https://x.test/ok", "https://x.test/no", env={})
    assert stub["configured"] is False
    assert stub["missing"] == ["STRIPE_SECRET_KEY", "STRIPE_PRICE_PRO"]
    assert "no charge" in stub["error"]
    free = stripe_checkout_stub("free", "https://x.test/ok", "https://x.test/no", env={})
    assert free["configured"] is False and "no checkout" in free["error"]
    env = {"STRIPE_SECRET_KEY": "sk_test_dummy", "STRIPE_PRICE_TEAM": "price_dummy"}
    ready = stripe_checkout_stub("team", "https://x.test/ok", "https://x.test/no", env=env)
    assert ready["configured"] is True
    assert ready["payload"]["mode"] == "subscription"
    assert ready["payload"]["line_items"] == [{"price": "price_dummy", "quantity": 1}]
    assert ready["payload"]["success_url"] == "https://x.test/ok"
    assert "sk_test_dummy" not in json.dumps(ready)  # secret never echoed
