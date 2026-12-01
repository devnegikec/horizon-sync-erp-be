"""Idempotent seeding of the three default catalog plans.

Creates the global (``organization_id IS NULL``) Basic / Standard / Enterprise
plans and, when a plan has no published version yet, a published version so any
organization can immediately self-serve a subscription from the platform or be
assigned one by operations.

The prices/credits below are placeholders for the initial rollout — edit the
``DEFAULT_PLAN_SPECS`` values (or pass ``specs``) to match the commercial
catalog. Re-running the seeder is safe: existing plans are left untouched and a
plan that already has a published version is skipped.

Usage (inside the core-service container)::

    python -m scripts.seed_subscription_plans
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.repositories.subscription_repository import SubscriptionRepository
from app.schemas.subscription import (
    PlanCreateRequest,
    PlanPublishRequest,
    PlanVersionCreateRequest,
)
from app.services.subscription_plan_service import SubscriptionPlanService


@dataclass(frozen=True)
class DefaultPlanSpec:
    """Declarative description of a catalog plan and its first version."""

    code: str
    name: str
    description: str
    currency: str
    billing_cadence: str
    base_price: Decimal
    included_credits: Decimal
    id_weight: Decimal
    tax_rate: Decimal = Decimal("0")
    topup_allowed: bool = True


#: The three default plans shipped with the product. Values are placeholders.
DEFAULT_PLAN_SPECS: tuple[DefaultPlanSpec, ...] = (
    DefaultPlanSpec(
        code="BASIC",
        name="Basic",
        description="Entry plan for a single warehouse team getting started.",
        currency="USD",
        billing_cadence="monthly",
        base_price=Decimal("29.00"),
        included_credits=Decimal("1000"),
        id_weight=Decimal("1"),
        topup_allowed=True,
    ),
    DefaultPlanSpec(
        code="STANDARD",
        name="Standard",
        description="Growing operations that need higher volume and top-ups.",
        currency="USD",
        billing_cadence="monthly",
        base_price=Decimal("99.00"),
        included_credits=Decimal("5000"),
        id_weight=Decimal("0.500000"),
        topup_allowed=True,
    ),
    DefaultPlanSpec(
        code="ENTERPRISE",
        name="Enterprise",
        description="High-volume multi-site deployments billed annually.",
        currency="USD",
        billing_cadence="annually",
        base_price=Decimal("9900.00"),
        included_credits=Decimal("100000"),
        id_weight=Decimal("0.250000"),
        topup_allowed=True,
    ),
)


@dataclass(frozen=True)
class PlanSeedResult:
    """Outcome for a single plan. ``action`` is ``created``/``published``/``unchanged``."""

    code: str
    plan_id: str
    action: str


def seed_default_plans(
    db: Session,
    *,
    specs: tuple[DefaultPlanSpec, ...] = DEFAULT_PLAN_SPECS,
    plan_service: SubscriptionPlanService | None = None,
    repo: SubscriptionRepository | None = None,
    effective_from: datetime | None = None,
) -> list[PlanSeedResult]:
    """Ensure each default plan exists with a published version.

    Idempotent: a plan that already exists is reused and one that already has a
    published version is left untouched. ``plan_service`` and ``repo`` are
    injectable to keep the function unit-testable without a database.
    """

    repo = repo or SubscriptionRepository(db)
    service = plan_service or SubscriptionPlanService(db)
    effective_from = effective_from or datetime.now(UTC)

    results: list[PlanSeedResult] = []

    for spec in specs:
        plan = repo.get_plan_by_code(None, spec.code)
        actions: list[str] = []

        if plan is None:
            created = service.create_plan(
                PlanCreateRequest(
                    code=spec.code,
                    name=spec.name,
                    description=spec.description,
                    currency=spec.currency,
                )
            )
            plan_id = _as_uuid(created["id"])
            actions.append("created")
        else:
            plan_id = plan.id

        if repo.get_published_version(plan_id) is None:
            version = service.create_version(
                plan_id,
                PlanVersionCreateRequest(
                    billing_cadence=spec.billing_cadence,
                    base_price=spec.base_price,
                    tax_rate=spec.tax_rate,
                    included_credits=spec.included_credits,
                    id_weight=spec.id_weight,
                    topup_allowed=spec.topup_allowed,
                    effective_from=effective_from,
                ),
            )
            version_id = _as_uuid(version["id"])
            service.approve_version(plan_id, version_id)
            service.publish_version(
                plan_id,
                version_id,
                PlanPublishRequest(effective_from=effective_from),
            )
            actions.append("published")

        results.append(
            PlanSeedResult(
                code=spec.code,
                plan_id=str(plan_id),
                action="+".join(actions) if actions else "unchanged",
            )
        )

    return results


def _as_uuid(value: UUID | str) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))
