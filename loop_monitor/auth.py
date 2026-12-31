"""Multi-user auth: users, roles, and hashed bearer tokens.

Design (local-first, loopback-safe):

- **No users configured** (no ``--users-file`` / ``LOOP_USERS_FILE``, or an
  empty store): behaviour is exactly the original single-owner monitor —
  dashboard/snapshot readable, chat and billing loopback-only.
- **Users configured**: dashboard and API require a token
  (``Authorization: Bearer <token>`` or ``X-Loop-Token: <token>``).
  Roles: ``viewer`` (read), ``editor`` (read + chat), ``owner``
  (read + chat + user admin + billing). Non-loopback clients without a
  valid token get 403; loopback clients without one get 401 (so a local
  user knows to supply a token); a valid token with an insufficient role
  gets 403. ``GET /api/health`` stays open — it returns no data and
  exists for liveness probes.

Tokens are generated with :mod:`secrets`, shown **once** at creation, and
stored only as SHA-256 hashes in a JSON user store. Verification hashes
the presented token and compares with :func:`hmac.compare_digest`, so
plaintext tokens never touch disk and comparison is constant-time per
candidate. There are no passwords and no sessions/cookies: header tokens
only, which keeps CSRF out of scope but means a browser navigation cannot
carry the token — use a reverse proxy that injects the header, an API
client, or a future cookie-login layer in front. Treat the users file
like a credential file (it holds token hashes): keep it out of git and
readable only by the owner (``chmod 600``). Serve over TLS (or loopback /
SSH tunnel) before exposing tokens beyond this machine — a bearer token
over plain HTTP on a LAN is a shared secret in cleartext.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROLES = ("viewer", "editor", "owner")

PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": frozenset({"read"}),
    "editor": frozenset({"read", "chat"}),
    "owner": frozenset({"read", "chat", "user_admin", "billing"}),
}

USERS_FILE_ENV = "LOOP_USERS_FILE"
TOKEN_PREFIX = "loop_"


def hash_token(token: str) -> str:
    """SHA-256 hex digest of a token; the only form ever stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    """A fresh bearer token (shown once, never stored in plaintext)."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def role_has_permission(role: str, permission: str) -> bool:
    return permission in PERMISSIONS.get(role, frozenset())


@dataclass
class User:
    name: str
    role: str
    token_hash: str
    created_at: str = ""

    def public_dict(self) -> dict[str, Any]:
        """User record without the token hash (safe to list/print)."""
        return {"name": self.name, "role": self.role, "created_at": self.created_at}


@dataclass
class UserStore:
    """JSON-backed user store: ``{"users": [{name, role, token_hash, ...}]}``."""

    path: Path | None = None
    users: list[User] = field(default_factory=list)

    @property
    def configured(self) -> bool:
        """True when at least one user exists (auth is enforced)."""
        return bool(self.users)

    def get(self, name: str) -> User | None:
        return next((u for u in self.users if u.name == name), None)

    def add_user(self, name: str, role: str) -> str:
        """Create a user, persist, and return the token (shown once)."""
        name = name.strip()
        if not name:
            raise ValueError("user name must not be empty")
        if role not in ROLES:
            raise ValueError(f"role must be one of {', '.join(ROLES)} (got {role!r})")
        if self.get(name) is not None:
            raise ValueError(f"user {name!r} already exists")
        token = generate_token()
        self.users.append(
            User(
                name=name,
                role=role,
                token_hash=hash_token(token),
                created_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        )
        self.save()
        return token

    def remove_user(self, name: str) -> bool:
        """Remove a user and persist; False when no such user."""
        before = len(self.users)
        self.users = [u for u in self.users if u.name != name]
        if len(self.users) == before:
            return False
        self.save()
        return True

    def authenticate(self, token: str | None) -> User | None:
        """Return the user owning ``token``, else None (constant-time)."""
        if not token:
            return None
        presented = hash_token(token)
        match: User | None = None
        for user in self.users:
            if hmac.compare_digest(presented, user.token_hash):
                match = user
        return match

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "users": [
                {
                    "name": u.name,
                    "role": u.role,
                    "token_hash": u.token_hash,
                    "created_at": u.created_at,
                }
                for u in self.users
            ]
        }
        self.path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass


def resolve_users_file(
    explicit: str | Path | None = None, env: dict[str, str] | None = None
) -> Path | None:
    """Users file from the explicit argument or ``LOOP_USERS_FILE``."""
    if explicit:
        return Path(explicit)
    environ = os.environ if env is None else env
    value = environ.get(USERS_FILE_ENV, "").strip()
    return Path(value) if value else None


def load_user_store(path: str | Path | None) -> UserStore:
    """Load the store at ``path``; missing file means an empty store.

    A present-but-corrupt file raises ``ValueError`` — auth must fail
    closed, never silently fall back to open access.
    """
    if path is None:
        return UserStore()
    store_path = Path(path)
    if not store_path.is_file():
        return UserStore(path=store_path)
    try:
        raw = json.loads(store_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"could not read users file {store_path}: {exc}") from exc
    entries = raw.get("users") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"users file {store_path} must be an object with a 'users' list")
    users: list[User] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"users file {store_path} has a non-object user entry")
        name, role, token_hash = entry.get("name"), entry.get("role"), entry.get("token_hash")
        if not (isinstance(name, str) and name and isinstance(token_hash, str) and token_hash):
            raise ValueError(f"users file {store_path} has a user missing name/token_hash")
        if role not in ROLES:
            raise ValueError(f"users file {store_path}: user {name!r} has unknown role {role!r}")
        created = entry.get("created_at")
        users.append(
            User(
                name=name,
                role=str(role),
                token_hash=token_hash,
                created_at=created if isinstance(created, str) else "",
            )
        )
    return UserStore(path=store_path, users=users)


def extract_token(headers: Any) -> str | None:
    """Bearer / X-Loop-Token header value, else None.

    ``headers`` is any mapping-like with ``.get`` (http.client headers,
    a plain dict in tests).
    """
    authorization = headers.get("Authorization") or headers.get("authorization")
    if isinstance(authorization, str) and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return token
    header_token = headers.get("X-Loop-Token") or headers.get("x-loop-token")
    if isinstance(header_token, str) and header_token.strip():
        return header_token.strip()
    return None


@dataclass
class AuthResult:
    allowed: bool
    status: int  # HTTP status to return when not allowed (401/403)
    user: User | None
    error: str


def check_access(
    store: UserStore,
    headers: Any,
    permission: str,
    *,
    is_loopback: bool,
) -> AuthResult:
    """Decide access for one request (see module docstring for the rules)."""
    if not store.configured:
        if permission == "read" or is_loopback:
            return AuthResult(True, 200, None, "")
        return AuthResult(
            False,
            403,
            None,
            f"forbidden: {permission} is available to the owner on loopback only "
            "(configure users to allow token access)",
        )
    user = store.authenticate(extract_token(headers))
    if user is None:
        if is_loopback:
            return AuthResult(False, 401, None, "unauthorized: a valid user token is required")
        return AuthResult(False, 403, None, "forbidden: a valid user token is required")
    if not role_has_permission(user.role, permission):
        return AuthResult(
            False,
            403,
            user,
            f"forbidden: role {user.role!r} does not have {permission!r} permission",
        )
    return AuthResult(True, 200, user, "")
