"""Razorpay checkout orchestration for credit top-ups.

Two entry points:

* :func:`start_razorpay_checkout` — authenticated: turns a pending top-up order
  into a Razorpay Payment Link and stores the hosted ``short_url`` on the order.
* :func:`handle_razorpay_webhook` — unauthenticated: verifies the webhook
  signature, deduplicates the event, and marks the matching order paid (which
  grants the credit batch exactly once via the credit engine).
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import settings
from app.models.subscription import BillingProviderEvent, TopupOrder
from app.services.credit_engine_service import CreditEngineService, credit_error
from app.services.razorpay_service import RazorpayError, RazorpayService

logger = logging.getLogger(__name__)

PENDING_ORDER_STATUSES = ("created", "pending")
PAID_EVENT_TYPES = ("payment_link.paid", "payment.captured", "order.paid")


async def start_razorpay_checkout(db: Session, order: TopupOrder) -> dict:
    """Create a Razorpay Payment Link for ``order`` and persist the result."""
    if order.status not in PENDING_ORDER_STATUSES:
        raise credit_error(
            "ORDER_NOT_PENDING",
            f"This order is {order.status} and can no longer be paid",
            409,
        )
    # Re-using an existing link keeps retries idempotent.
    if order.checkout_url and order.provider_ref:
        return CreditEngineService._order_dict(order)

    service = RazorpayService()
    if not service.enabled:
        raise credit_error(
            "PAYMENT_PROVIDER_UNAVAILABLE",
            "Online payments are not enabled. Contact billing@ciphercode.ai.",
            409,
        )

    link = await service.create_payment_link(
        amount=order.amount,
        currency=order.currency,
        reference_id=str(order.id),
        description=f"Credit top-up · {order.credits} credits",
        notes={
            "order_id": str(order.id),
            "organization_id": str(order.organization_id),
        },
        callback_url=f"{settings.app_public_url.rstrip('/')}/settings?tab=subscription",
    )

    order.provider = "razorpay"
    order.provider_ref = link.get("id")
    order.checkout_url = link.get("short_url")
    db.commit()
    db.refresh(order)
    return CreditEngineService._order_dict(order)


def _parse_event(raw_body: bytes) -> dict:
    try:
        return json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise RazorpayError(
            "Invalid webhook payload", code="INVALID_PAYLOAD", status_code=400
        ) from exc


def _load_event_record(
    db: Session, event: dict, event_id: str, event_type: str
) -> BillingProviderEvent | None:
    """Return the event row to process, or ``None`` when already processed."""
    record = (
        db.query(BillingProviderEvent)
        .filter(BillingProviderEvent.provider_event_id == event_id)
        .first()
    )
    if record is not None and record.processed_at is not None:
        return None
    if record is None:
        record = BillingProviderEvent(
            provider="razorpay",
            provider_event_id=event_id,
            event_type=event_type,
            payload=event,
            signature_verified=True,
        )
        db.add(record)
        db.flush()
    return record


def _find_order(
    db: Session,
    link_entity: dict,
    payment_entity: dict,
    provider_ref: str | None,
):
    """Resolve the top-up order for an event, falling back to its notes."""
    engine = CreditEngineService(db)
    order = engine.credit_repo.get_order_by_provider_ref(provider_ref or "")
    if order is not None:
        return engine, order

    notes = link_entity.get("notes") or payment_entity.get("notes") or {}
    order_id = notes.get("order_id")
    if not order_id:
        return engine, None
    try:
        pk = UUID(str(order_id))
    except (ValueError, TypeError):
        return engine, None
    return engine, db.query(TopupOrder).filter(TopupOrder.id == pk).first()


def handle_razorpay_webhook(
    db: Session, raw_body: bytes, signature: str | None
) -> dict:
    """Verify + process a Razorpay webhook. Never raises for unknown events."""
    service = RazorpayService()
    if not service.enabled:
        raise RazorpayError(
            "Razorpay webhooks are not configured",
            code="PAYMENT_PROVIDER_UNAVAILABLE",
            status_code=503,
        )
    if not service.verify_webhook_signature(raw_body, signature):
        raise RazorpayError(
            "Invalid webhook signature",
            code="INVALID_SIGNATURE",
            status_code=400,
        )

    event = _parse_event(raw_body)
    event_type: str = event.get("event", "unknown")
    event_id: str = (
        event.get("event_id") or event.get("id") or hashlib.sha256(raw_body).hexdigest()
    )

    record = _load_event_record(db, event, event_id, event_type)
    if record is None:
        return {"status": "duplicate", "event": event_type}

    if event_type not in PAID_EVENT_TYPES:
        record.processed_at = datetime.now(UTC)
        db.commit()
        return {"status": "ignored", "event": event_type}

    payload = event.get("payload") or {}
    link_entity = (payload.get("payment_link") or {}).get("entity") or {}
    payment_entity = (payload.get("payment") or {}).get("entity") or {}

    provider_ref = link_entity.get("id") or (payment_entity.get("notes") or {}).get(
        "payment_link_id"
    )
    payment_id = payment_entity.get("id")

    engine, order = _find_order(db, link_entity, payment_entity, provider_ref)
    if order is None:
        record.processed_at = datetime.now(UTC)
        db.commit()
        logger.warning(
            "Razorpay webhook %s: no order for ref %s", event_type, provider_ref
        )
        return {"status": "order_not_found", "event": event_type}

    record.organization_id = order.organization_id
    if order.status != "paid":
        engine.mark_topup_paid(
            order.organization_id, order.id, payment_id or provider_ref
        )
        if payment_id:
            order.provider_payment_id = payment_id
    record.processed_at = datetime.now(UTC)
    db.commit()
    return {"status": "processed", "event": event_type, "order_id": str(order.id)}
