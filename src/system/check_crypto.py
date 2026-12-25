import logging

import aiohttp

logger = logging.getLogger(__name__)


async def check_current(crypto_name):
    """Return a Binance price for the coin if a USDT/RUB pair exists.

    Used to validate new listings: many legit coins have no RUB pair on
    Binance, so USDT is tried first. Returns False when neither quote
    yields a price (unknown symbol or Binance unreachable).
    """
    for quote in ("USDT", "RUB"):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"https://api.binance.com/api/v3/ticker/price?symbol={crypto_name}{quote}",
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as response:
                    data = await response.json()
                    if data.get("price"):
                        return data["price"]
        except Exception:
            logger.warning(
                "Binance price check failed for %s%s",
                crypto_name,
                quote,
                exc_info=True,
            )
    return False
