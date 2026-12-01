"""Unit tests for the subscription plan lifecycle service (no database)."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.schemas.subscription import (
    PlanCreateRequest,
    PlanPublishRequest,
    PlanRetireRequest,
    PlanVersionCreateRequest,
    PlanVersionUpdateRequest,
)
from app.services.subscription_plan_service import SubscriptionPlanService


def _plan(**overrides):
    plan = {
        "id": uuid4(),
        "organization_id": None,
        "code": "BASIC",
        "name": "Basic",
        "description": None,
        "currency": "USD",
        "is_active": True,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    plan.update(overrides)
    return SimpleNamespace(**plan)


def _version(**overrides):
    version = {
        "id": uuid4(),
        "plan_id": uuid4(),
        "version": 1,
        "billing_cadence": "monthly",
        "base_price": Decimal("10"),
        "tax_rate": Decimal("0"),
        "included_credits": Decimal("100"),
        "id_weight": Decimal("1"),
        "topup_allowed": True,
        "effective_from": None,
        "effective_to": None,
        "status": "draft",
        "approved_by": None,
        "approved_at": None,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    version.update(overrides)
    return SimpleNamespace(**version)


@pytest.fixture
def service():
    db = MagicMock()
    with patch(
        "app.services.subscription_plan_service.SubscriptionRepository"
    ) as mock_repo:
        svc = SubscriptionPlanService(db)
        svc.repo = mock_repo.return_value
        yield svc


class TestCreatePlan:
    def test_rejects_duplicate_code(self, service):
        service.repo.get_plan_by_code.return_value = _plan()

        with pytest.raises(HTTPException) as exc:
            service.create_plan(
                PlanCreateRequest(code="basic", name="Basic", currency="USD")
            )

        assert exc.value.status_code == 409
        assert exc.value.detail["code"] == "PLAN_CODE_EXISTS"

    def test_normalises_code_and_commits(self, service):
        service.repo.get_plan_by_code.return_value = None
        plan = _plan(code="BASIC")
        service.repo.create_plan.return_value = plan
        service.repo.get_published_version.return_value = None

        result = service.create_plan(
            PlanCreateRequest(code=" basic ", name=" Basic ", currency="usd")
        )

        assert result["code"] == "BASIC"
        service.repo.create_plan.assert_called_once()
        assert service.repo.create_plan.call_args.args[0]["currency"] == "USD"
        service.db.commit.assert_called_once()


class TestCreateVersion:
    def test_missing_plan_raises_404(self, service):
        service.repo.get_plan.return_value = None

        with pytest.raises(HTTPException) as exc:
            service.create_version(
                uuid4(), PlanVersionCreateRequest(billing_cadence="monthly")
            )

        assert exc.value.status_code == 404
        assert exc.value.detail["code"] == "PLAN_NOT_FOUND"


class TestUpdateVersion:
    def test_only_draft_versions_editable(self, service):
        plan_id = uuid4()
        service.repo.get_version.return_value = _version(
            plan_id=plan_id, status="published"
        )

        with pytest.raises(HTTPException) as exc:
            service.update_version(
                plan_id,
                service.repo.get_version.return_value.id,
                PlanVersionUpdateRequest(),
            )

        assert exc.value.detail["code"] == "VERSION_NOT_DRAFT"


class TestPublishVersion:
    def test_requires_approved_status(self, service):
        plan_id = uuid4()
        version = _version(plan_id=plan_id, status="draft")
        service.repo.get_version.return_value = version

        with pytest.raises(HTTPException) as exc:
            service.publish_version(plan_id, version.id, PlanPublishRequest())

        assert exc.value.detail["code"] == "VERSION_NOT_APPROVED"

    def test_rejects_effective_range_overlap(self, service):
        plan_id = uuid4()
        version = _version(plan_id=plan_id, status="approved")
        service.repo.get_version.return_value = version
        service.repo.find_published_overlap.return_value = SimpleNamespace(version=1)

        with pytest.raises(HTTPException) as exc:
            service.publish_version(plan_id, version.id, PlanPublishRequest())

        assert exc.value.detail["code"] == "EFFECTIVE_RANGE_OVERLAP"

    def test_publishes_and_commits(self, service):
        plan_id = uuid4()
        version = _version(plan_id=plan_id, status="approved")
        service.repo.get_version.return_value = version
        service.repo.find_published_overlap.return_value = None

        result = service.publish_version(
            plan_id,
            version.id,
            PlanPublishRequest(effective_from=datetime(2026, 2, 1, tzinfo=UTC)),
        )

        assert result["status"] == "published"
        service.db.commit.assert_called_once()


class TestRetireVersion:
    def test_requires_published_status(self, service):
        plan_id = uuid4()
        version = _version(plan_id=plan_id, status="approved")
        service.repo.get_version.return_value = version

        with pytest.raises(HTTPException) as exc:
            service.retire_version(
                plan_id,
                version.id,
                PlanRetireRequest(effective_to=datetime(2026, 12, 1, tzinfo=UTC)),
            )

        assert exc.value.detail["code"] == "VERSION_NOT_PUBLISHED"
