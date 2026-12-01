"""Unit tests for the default subscription plan seeder (no database)."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.schemas.subscription import PlanCreateRequest
from app.services.subscription_seed_service import (
    DEFAULT_PLAN_SPECS,
    DefaultPlanSpec,
    seed_default_plans,
)


def _spec(code: str = "BASIC") -> DefaultPlanSpec:
    return DefaultPlanSpec(
        code=code,
        name=code.title(),
        description=f"{code} plan",
        currency="USD",
        billing_cadence="monthly",
        base_price=Decimal("10.00"),
        included_credits=Decimal("100"),
        id_weight=Decimal("1"),
    )


def _service_and_repo():
    service = MagicMock(name="SubscriptionPlanService")
    repo = MagicMock(name="SubscriptionRepository")
    service.create_plan.return_value = {"id": uuid4()}
    service.create_version.return_value = {"id": uuid4()}
    return service, repo


def test_default_specs_cover_basic_standard_enterprise():
    codes = [spec.code for spec in DEFAULT_PLAN_SPECS]
    assert codes == ["BASIC", "STANDARD", "ENTERPRISE"]


def test_seed_creates_and_publishes_missing_plan():
    service, repo = _service_and_repo()
    repo.get_plan_by_code.return_value = None
    repo.get_published_version.return_value = None

    results = seed_default_plans(
        db=MagicMock(),
        specs=(_spec(),),
        plan_service=service,
        repo=repo,
        effective_from=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert len(results) == 1
    assert results[0].code == "BASIC"
    assert results[0].action == "created+published"
    service.create_plan.assert_called_once_with(
        PlanCreateRequest(
            code="BASIC",
            name="Basic",
            description="BASIC plan",
            currency="USD",
        )
    )
    service.create_version.assert_called_once()
    service.approve_version.assert_called_once()
    service.publish_version.assert_called_once()


def test_seed_is_idempotent_when_plan_already_published():
    service, repo = _service_and_repo()
    repo.get_plan_by_code.return_value = SimpleNamespace(id=uuid4())
    repo.get_published_version.return_value = SimpleNamespace(id=uuid4(), version=1)

    results = seed_default_plans(
        db=MagicMock(), specs=(_spec(),), plan_service=service, repo=repo
    )

    assert results[0].action == "unchanged"
    service.create_plan.assert_not_called()
    service.create_version.assert_not_called()
    service.publish_version.assert_not_called()


def test_seed_publishes_version_for_existing_unpublished_plan():
    service, repo = _service_and_repo()
    repo.get_plan_by_code.return_value = SimpleNamespace(id=uuid4())
    repo.get_published_version.return_value = None

    results = seed_default_plans(
        db=MagicMock(), specs=(_spec("STANDARD"),), plan_service=service, repo=repo
    )

    assert results[0].action == "published"
    service.create_plan.assert_not_called()
    service.create_version.assert_called_once()
    service.publish_version.assert_called_once()


def test_seed_uses_default_specs_when_none_given():
    service, repo = _service_and_repo()
    repo.get_plan_by_code.return_value = SimpleNamespace(id=uuid4())
    repo.get_published_version.return_value = SimpleNamespace(id=uuid4(), version=1)

    results = seed_default_plans(db=MagicMock(), plan_service=service, repo=repo)

    assert [r.code for r in results] == ["BASIC", "STANDARD", "ENTERPRISE"]


def test_seed_treats_string_ids_from_service():
    """Services may return ids as strings; the seeder must normalise them."""
    service, repo = _service_and_repo()
    service.create_plan.return_value = {"id": str(uuid4())}
    service.create_version.return_value = {"id": str(uuid4())}
    repo.get_plan_by_code.return_value = None
    repo.get_published_version.return_value = None

    with (
        patch(
            "app.services.subscription_seed_service.SubscriptionPlanService",
            return_value=service,
        ),
        patch(
            "app.services.subscription_seed_service.SubscriptionRepository",
            return_value=repo,
        ),
    ):
        results = seed_default_plans(db=MagicMock(), specs=(_spec(),))

    assert results[0].action == "created+published"
