"""Razorpay payment gateway integration.

Scope: self-serve credit top-ups for subscription billing. We deliberately use
Razorpay **Payment Links** (a hosted `short_url`) instead of the JS checkout so
the existing "open checkout_url in a new tab and poll the order" UX keeps
working unchanged, and no publishable key needs to ship to the browser.

Docs: https://razorpay.com/docs/api/payments/payment-links/

Configuration is read from :class:`app.config.Settings` and is entirely
optional — when ``RAZORPAY_ENABLED`` is false every method still behaves
safely (``enabled`` returns False, callers return a clear 409).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class RazorpayError(Exception):
    """Raised when Razorpay rejects a request or is not configured."""

    def __init__(
        self, message: str, *, code: str = "RAZORPAY_ERROR", status_code: int = 502
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code

    def to_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": str(self)}


def to_minor_units(amount: Decimal | str | float) -> int:
    """Convert a decimal amount to the smallest currency unit (e.g. paise)."""
    value = Decimal(str(amount))
    return int((value * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _hmac_sha256_hex(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


class RazorpayService:
    """Thin async client around the Razorpay REST API + signature checks."""

    def __init__(
        self,
        *,
        key_id: str | None = None,
        key_secret: str | None = None,
        webhook_secret: str | None = None,
        api_base_url: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.key_id = key_id if key_id is not None else settings.razorpay_key_id
        self.key_secret = (
            key_secret if key_secret is not None else settings.razorpay_key_secret
        )
        self.webhook_secret = (
            webhook_secret
            if webhook_secret is not None
            else settings.razorpay_webhook_secret
        )
        self.api_base_url = (api_base_url or settings.razorpay_api_base_url).rstrip("/")
        self.timeout = timeout or settings.razorpay_timeout_seconds

    @property
    def enabled(self) -> bool:
        return settings.razorpay_configured and bool(self.key_id and self.key_secret)

    # ── Payment Links ───────────────────────────────────────────────────────

    async def create_payment_link(
        self,
        *,
        amount: Decimal | str | float,
        currency: str | None,
        reference_id: str,
        description: str,
        notes: dict[str, str] | None = None,
        customer: dict[str, str] | None = None,
        callback_url: str | None = None,
        expire_by: int | None = None,
    ) -> dict[str, Any]:
        """Create a Razorpay Payment Link and return the raw entity.

        Raises :class:`RazorpayError` when disabled or the API call fails.
        """
        if not self.enabled:
            raise RazorpayError(
                "Razorpay is not configured on this server",
                code="PAYMENT_PROVIDER_UNAVAILABLE",
                status_code=503,
            )

        payload: dict[str, Any] = {
            "amount": to_minor_units(amount),
            "currency": (currency or settings.razorpay_default_currency).upper(),
            "accept_partial": False,
            "reference_id": reference_id,
            "description": description,
            "reminder_enable": False,
            "notify": {"sms": False, "email": False},
        }
        if notes:
            payload["notes"] = notes
        if customer:
            payload["customer"] = {k: v for k, v in customer.items() if v}
        if callback_url:
            payload["callback_url"] = callback_url
            payload["callback_method"] = "get"
        if expire_by:
            payload["expire_by"] = expire_by

        auth = httpx.BasicAuth(self.key_id, self.key_secret)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.api_base_url}/payment_links",
                    json=payload,
                    auth=auth,
                )
        except httpx.RequestError as exc:  # network/DNS/timeout
            logger.warning("Razorpay payment link request failed: %s", exc)
            raise RazorpayError(
                "Could not reach the payment provider. Please try again.",
                code="PAYMENT_PROVIDER_UNREACHABLE",
            ) from exc

        if response.status_code >= 400:
            detail = _safe_json(response) or {}
            error = (detail.get("error") or {}).get("description") or response.text
            logger.warning(
                "Razorpay payment link rejected (%s): %s",
                response.status_code,
                error,
            )
            raise RazorpayError(
                error or "The payment provider rejected the request.",
                code="PAYMENT_LINK_FAILED",
            )

        return response.json()

    # ── Signature verification ──────────────────────────────────────────────

    def verify_webhook_signature(self, body: bytes, signature: str | None) -> bool:
        """Validate the ``X-Razorpay-Signature`` header against the raw body."""
        if not self.webhook_secret or not signature:
            return False
        expected = _hmac_sha256_hex(self.webhook_secret, body)
        return hmac.compare_digest(expected, signature)

    def verify_payment_link_signature(
        self,
        *,
        payment_link_id: str,
        reference_id: str,
        payment_id: str,
        signature: str | None,
    ) -> bool:
        """Verify the checkout callback signature for a payment link.

        Razorpay signs ``payment_link_id|reference_id|payment_id`` with the key
        secret. Used only as a belt-and-braces check alongside the webhook.
        """
        if not self.key_secret or not signature:
            return False
        message = f"{payment_link_id}|{reference_id}|{payment_id}".encode()
        expected = hmac.new(
            self.key_secret.encode("utf-8"), message, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature)


def _safe_json(response: httpx.Response) -> dict[str, Any] | None:
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
