"""Billing: plans, entitlements, usage metering, Stripe checkout stub.

Pricing is **TBD** — plan limits are modelled now so usage can be metered
and entitlements checked, but no price is set and no charge can happen:

- :data:`PLANS` — ``free`` / ``pro`` / ``team`` with entitlements
  (traces per month, users, plugins, retention days; ``None`` = unlimited).
- :func:`meter_usage` — trace counts per repo / pillar / month, straight
  from the trace contract (no separate metering pipeline).
- :func:`check_entitlements` — allowed/reason per resource.
- :func:`stripe_checkout_stub` — builds the Stripe Checkout Session
  payload a future integration would POST. It reads
  ``STRIPE_SECRET_KEY`` and the plan's price-id env var
  (``STRIPE_PRICE_PRO`` / ``STRIPE_PRICE_TEAM``) from the environment
  only, returns a clear ``configured: False`` result when they are
  absent, and **never makes a network call or a charge**. The secret key
  value is never included in any return value.

Select the plan with ``LOOP_PLAN`` or ``--plan`` (default ``free``).
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from typing import Any

PLAN_ENV = "LOOP_PLAN"
STRIPE_SECRET_ENV = "STRIPE_SECRET_KEY"
STRIPE_CHECKOUT_ENDPOINT = "https://api.stripe.com/v1/checkout/sessions"


@dataclass(frozen=True)
class Plan:
    name: str
    max_traces_per_month: int | None  # None = unlimited
    max_users: int | None
    max_plugins: int | None
    retention_days: int | None
    monthly_price_usd: float | None = None  # TBD — pricing not set yet
    stripe_price_env: str | None = None  # env var holding the Stripe price id

    def public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "max_traces_per_month": self.max_traces_per_month,
            "max_users": self.max_users,
            "max_plugins": self.max_plugins,
            "retention_days": self.retention_days,
            "monthly_price_usd": self.monthly_price_usd,
            "pricing": "TBD" if self.monthly_price_usd is None else "set",
        }


PLANS: dict[str, Plan] = {
    "free": Plan(
        name="free",
        max_traces_per_month=1_000,
        max_users=1,
        max_plugins=3,
        retention_days=30,
    ),
    "pro": Plan(
        name="pro",
        max_traces_per_month=50_000,
        max_users=5,
        max_plugins=25,
        retention_days=180,
        stripe_price_env="STRIPE_PRICE_PRO",
    ),
    "team": Plan(
        name="team",
        max_traces_per_month=None,
        max_users=50,
        max_plugins=None,
        retention_days=365,
        stripe_price_env="STRIPE_PRICE_TEAM",
    ),
}


def get_plan(name: str | None = None, env: dict[str, str] | None = None) -> Plan:
    """Plan by name, else ``LOOP_PLAN``, else ``free``. Raises ValueError."""
    environ = os.environ if env is None else env
    chosen = (name or environ.get(PLAN_ENV) or "free").strip().lower()
    plan = PLANS.get(chosen)
    if plan is None:
        raise ValueError(f"unknown plan {chosen!r} (choose from {', '.join(PLANS)})")
    return plan


def _month_of(trace: dict[str, Any]) -> str:
    stamp = str(trace.get("timestamp") or "")
    return stamp[:7] if len(stamp) >= 7 and stamp[4] == "-" else "unknown"


def meter_usage(traces: list[dict[str, Any]], month: str | None = None) -> dict[str, Any]:
    """Meter trace usage, optionally for one ``YYYY-MM`` month.

    Without ``month`` every trace counts and a ``by_month`` breakdown is
    included; with ``month`` only that month's traces count.
    """
    selected = [t for t in traces if month is None or _month_of(t) == month]
    return {
        "month": month or "all",
        "total_traces": len(selected),
        "by_repo": dict(sorted(Counter(str(t.get("repo", "unknown")) for t in selected).items())),
        "by_pillar": dict(
            sorted(Counter(str(t.get("pillar", "unknown")) for t in selected).items())
        ),
        "by_month": dict(sorted(Counter(_month_of(t) for t in traces).items())),
    }


def _check(resource: str, used: int, limit: int | None) -> dict[str, Any]:
    allowed = limit is None or used <= limit
    reason = (
        f"{resource}: {used} used, unlimited"
        if limit is None
        else f"{resource}: {used} of {limit} used"
        + ("" if allowed else f" — over the limit by {used - limit}")
    )
    return {
        "resource": resource,
        "used": used,
        "limit": limit,
        "allowed": allowed,
        "reason": reason,
    }


def check_entitlements(
    plan: Plan,
    *,
    traces_this_month: int = 0,
    users: int = 0,
    plugins: int = 0,
    retention_days: int | None = None,
) -> dict[str, Any]:
    """Entitlement verdict for current usage against ``plan``."""
    checks = [
        _check("traces_per_month", traces_this_month, plan.max_traces_per_month),
        _check("users", users, plan.max_users),
        _check("plugins", plugins, plan.max_plugins),
    ]
    if retention_days is not None:
        checks.append(_check("retention_days", retention_days, plan.retention_days))
    reasons = [c["reason"] for c in checks if not c["allowed"]]
    return {
        "plan": plan.name,
        "allowed": not reasons,
        "checks": checks,
        "reasons": reasons or [f"within {plan.name} plan limits"],
    }


def billing_status(
    traces: list[dict[str, Any]],
    plan: Plan,
    *,
    month: str | None = None,
    users: int = 0,
    plugins: int = 0,
) -> dict[str, Any]:
    """Usage vs plan for ``GET /api/billing`` and the CLI.

    ``month`` defaults to the most recent month present in the traces
    (deterministic for a given trace set); pass ``YYYY-MM`` to pin it.
    """
    usage_all = meter_usage(traces)
    chosen_month = month
    if chosen_month is None:
        months = [m for m in usage_all["by_month"] if m != "unknown"]
        chosen_month = max(months) if months else "unknown"
    usage = meter_usage(traces, month=chosen_month)
    entitlements = check_entitlements(
        plan,
        traces_this_month=int(usage["total_traces"]),
        users=users,
        plugins=plugins,
    )
    return {
        "plan": plan.public_dict(),
        "month": chosen_month,
        "usage": usage,
        "users": users,
        "plugins": plugins,
        "entitlements": entitlements,
        "stripe_configured": bool(os.environ.get(STRIPE_SECRET_ENV)),
    }


def stripe_checkout_stub(
    plan_name: str,
    success_url: str,
    cancel_url: str,
    *,
    env: dict[str, str] | None = None,
    quantity: int = 1,
) -> dict[str, Any]:
    """Build a Stripe Checkout Session payload — stub, no network/charge.

    Returns ``configured: False`` with the missing env vars named when
    Stripe is not configured (the normal state until pricing/keys are
    decided). When configured, returns the payload a real integration
    would POST to :data:`STRIPE_CHECKOUT_ENDPOINT`; the secret key itself
    is never included.
    """
    plan = get_plan(plan_name)
    environ = os.environ if env is None else env
    if plan.name == "free":
        return {
            "configured": False,
            "plan": plan.name,
            "error": "the free plan needs no checkout",
            "missing": [],
        }
    missing: list[str] = []
    if not environ.get(STRIPE_SECRET_ENV):
        missing.append(STRIPE_SECRET_ENV)
    price_id = environ.get(plan.stripe_price_env or "", "")
    if not price_id:
        missing.append(plan.stripe_price_env or "STRIPE_PRICE_<PLAN>")
    if missing:
        return {
            "configured": False,
            "plan": plan.name,
            "error": (
                "Stripe not configured: set "
                + " and ".join(missing)
                + " in the environment (pricing/keys TBD); no charge was made"
            ),
            "missing": missing,
        }
    return {
        "configured": True,
        "plan": plan.name,
        "endpoint": STRIPE_CHECKOUT_ENDPOINT,
        "note": "stub payload only — this code makes no network call and no charge",
        "payload": {
            "mode": "subscription",
            "line_items": [{"price": price_id, "quantity": quantity}],
            "success_url": success_url,
            "cancel_url": cancel_url,
            "metadata": {"plan": plan.name},
        },
    }
