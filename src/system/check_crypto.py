import logging

import aiohttp

logger = logging.getLogger(__name__)


async def check_current(crypto_name):
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"https://api.binance.com/api/v3/ticker/price?symbol={crypto_name}RUB",
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                data = await response.json()
                return data["price"]
    except Exception:
        logger.warning(
            "Binance price check failed for %sRUB", crypto_name, exc_info=True
        )
        return False
