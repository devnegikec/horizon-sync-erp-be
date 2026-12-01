# Razorpay Integration (Subscription Billing / Credit Top-ups)

Self-serve credit top-ups are paid through **Razorpay Payment Links**. The web
app opens the hosted checkout URL, polls the top-up order, and credits are
granted **only after** a signature-verified webhook confirms payment.

## 1. Environment variables

Set these in the core-service environment (e.g. `core-service/.env`, Railway
variables, or your secret manager). All are optional — when
`RAZORPAY_ENABLED` is false the "Buy credits" button still creates orders but
online checkout is unavailable.

| Variable                    | Required | Description                                                                                                                       |
| --------------------------- | -------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `RAZORPAY_ENABLED`          | yes      | `true` to enable online checkout.                                                                                                 |
| `RAZORPAY_KEY_ID`           | yes      | Razorpay API key id (`rzp_live_...` / `rzp_test_...`).                                                                            |
| `RAZORPAY_KEY_SECRET`       | yes      | Razorpay API key secret. **Never expose to the browser.**                                                                         |
| `RAZORPAY_WEBHOOK_SECRET`   | yes      | Secret configured on the Razorpay webhook (used to verify signatures).                                                            |
| `RAZORPAY_API_BASE_URL`     | no       | Defaults to `https://api.razorpay.com/v1`.                                                                                        |
| `RAZORPAY_DEFAULT_CURRENCY` | no       | Fallback currency when an order has none. Defaults to `INR`.                                                                      |
| `APP_PUBLIC_URL`            | no       | Absolute URL of the web app used for the payment callback, e.g. `https://app.ciphercode.ai`. Defaults to `http://localhost:4200`. |

Example:

```env
RAZORPAY_ENABLED=true
RAZORPAY_KEY_ID=rzp_test_xxxxxxxx
RAZORPAY_KEY_SECRET=xxxxxxxxxxxxxxxx
RAZORPAY_WEBHOOK_SECRET=whsec_xxxxxxxx
APP_PUBLIC_URL=https://app.ciphercode.ai
```

Settings live in `app/config.py` (`Settings.razorpay_*`, `Settings.razorpay_configured`).

## 2. Razorpay dashboard setup

1. Create a webhook pointing at:

   ```
   {CORE_API_BASE_URL}/api/v1/account/razorpay/webhook
   ```

2. Subscribe to the events:

   - `payment_link.paid`
   - `payment.captured`

3. Copy the webhook secret into `RAZORPAY_WEBHOOK_SECRET`.
4. Enable **Payment Links** in the Razorpay account (Settings → Payment methods).

> The webhook endpoint is intentionally unauthenticated (no JWT) but rejects
> any request whose `X-Razorpay-Signature` does not match the HMAC-SHA256 of
> the raw body. Events are deduplicated in `billing_provider_events`.

## 3. Request flow

```
Web app → POST /api/v1/account/topups/quotes        (server-priced quote)
Web app → POST /api/v1/account/topups/orders        (idempotent order, pending)
Web app → POST /api/v1/account/topups/orders/{id}/checkout
              → RazorpayService.create_payment_link()
              → order.provider='razorpay', provider_ref=<link id>, checkout_url=<short_url>
Web app opens checkout_url, polls:
Web app → GET  /api/v1/account/topups/orders/{id}
Razorpay → POST /api/v1/account/razorpay/webhook    (payment_link.paid)
              → verify signature → dedupe → mark_topup_paid() → grant credit batch
```

## 4. Code map

- `app/services/razorpay_service.py` — async REST client (payment links) + HMAC signature verification.
- `app/services/billing_checkout_service.py` — checkout orchestration + webhook processing.
- `app/api/v1/endpoints/account_billing.py` — `GET /billing/provider`, `POST /topups/orders/{id}/checkout`, `POST /razorpay/webhook`.
- `app/api/v1/endpoints/public_billing.py` — `GET /public/plans` (pricing page catalog).
- Frontend: `apps/platform/src/app/pages/pricing.tsx`, `features/subscription/*`.

## 5. Tests

Unit-test the signature check and event parsing without network access by
injecting a `RazorpayService(key_id=..., key_secret=..., webhook_secret=...)`
and calling `verify_webhook_signature` / `handle_razorpay_webhook`.
