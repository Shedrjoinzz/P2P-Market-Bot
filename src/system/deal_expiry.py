"""Background sweep expiring unpaid deals past their payment deadline.

Mirrors the rates-update loop pattern in update_currency.py: log cycle
failures and keep polling instead of dying with the task.
"""

import asyncio
import logging

from src.processing import data_processing as datapro

logger = logging.getLogger(__name__)


async def while_expire_orders(flag=True):
    while flag:
        try:
            expired = await datapro.processing_expire_orders()
            if expired:
                logger.info("Expired %s unpaid deal(s)", expired)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Deal expiry cycle failed; retrying after delay")
        await asyncio.sleep(60)
