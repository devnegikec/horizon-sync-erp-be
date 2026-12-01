"""Seed the default Basic / Standard / Enterprise subscription plans.

Run inside the core-service container (after migration 136 is applied)::

    python -m scripts.seed_subscription_plans

Idempotent — safe to run repeatedly. Existing plans and published versions are
not modified.
"""

from __future__ import annotations

import logging
import sys

from app.database import SessionLocal
from app.services.subscription_seed_service import seed_default_plans

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("seed_subscription_plans")


def main() -> int:
    db = SessionLocal()
    try:
        results = seed_default_plans(db)
        for result in results:
            logger.info(
                "%-10s %-22s plan_id=%s", result.code, result.action, result.plan_id
            )
        logger.info("Seeded %d default plans.", len(results))
        return 0
    except Exception:  # pragma: no cover - CLI surface
        db.rollback()
        logger.exception("Failed to seed default subscription plans")
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
