import asyncio
import logging

import aiohttp

from src.processing import data_processing as datapro

logger = logging.getLogger(__name__)


async def update_cryptocurrency_price(parts: list) -> dict:
    crypto_currents = {}
    async with aiohttp.ClientSession() as session:
        for part in parts:
            try:
                async with session.get(
                    f"https://api.binance.com/api/v1/ticker/price?symbol={part}",
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as response:
                    data = await response.json()
                    crypto_currents[data["symbol"]] = float(data["price"])
            except Exception:
                logger.warning("Failed to fetch price for %s", part, exc_info=True)
    return crypto_currents


async def while_method_update(flag):
    while flag:
        try:
            _listing_crypto = await datapro.processing_select_listing_crypto()
            _listpart_symbols = ("RUB", "USDT", "UAH", "EUR")
            new_parts = []
            if _listing_crypto:
                for crypto in _listing_crypto:
                    for part in _listpart_symbols:
                        new_parts.append(crypto + part)
            rates = await update_cryptocurrency_price(new_parts)
            logger.debug("Updated rates: %s", rates)
            await datapro.processing_update_currency(rates)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Cryptocurrency rate update cycle failed; retrying after delay"
            )
        await asyncio.sleep(10)
