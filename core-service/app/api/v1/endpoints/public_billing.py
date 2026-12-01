"""Public billing endpoints — no authentication.

Exposes the published plan catalog so the marketing/pricing page can render
prices without an account. Only globally-scoped (``organization_id IS NULL``)
active plans with a *published* version are returned.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.subscription import (
    PLAN_VERSION_STATUS_PUBLISHED,
    SubscriptionPlan,
    SubscriptionPlanVersion,
)

router = APIRouter()


@router.get(
    "/plans",
    summary="Published pricing plans (public catalog)",
)
def list_public_plans(db: Session = Depends(get_db)):
    plans = (
        db.query(SubscriptionPlan)
        .filter(
            SubscriptionPlan.organization_id.is_(None),
            SubscriptionPlan.is_active.is_(True),
        )
        .order_by(SubscriptionPlan.code.asc())
        .all()
    )

    items = []
    for plan in plans:
        version = (
            db.query(SubscriptionPlanVersion)
            .filter(
                SubscriptionPlanVersion.plan_id == plan.id,
                SubscriptionPlanVersion.status == PLAN_VERSION_STATUS_PUBLISHED,
            )
            .order_by(SubscriptionPlanVersion.version.desc())
            .first()
        )
        if version is None:
            continue
        items.append(
            {
                "code": plan.code,
                "name": plan.name,
                "description": plan.description,
                "currency": plan.currency,
                "billing_cadence": version.billing_cadence,
                "base_price": version.base_price,
                "included_credits": version.included_credits,
                "id_weight": version.id_weight,
                "topup_allowed": version.topup_allowed,
                "version": version.version,
            }
        )
    return {"items": items}
