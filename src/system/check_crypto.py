import logging

import aiohttp

logger = logging.getLogger(__name__)


async def check_current(crypto_name):
    """Return a Binance price for the coin if a USDT/RUB pair exists.

    Used to validate new listings: many legit coins have no RUB pair on
    Binance, so USDT is tried first. Returns False when neither quote
    yields a price (unknown symbol or Binance unreachable).
    """
    # Session creation itself is inside the try: a failure there must
    # degrade to False + warning, not propagate (contract: price or False).
    try:
        session_context = aiohttp.ClientSession()
    except Exception as exc:
        logger.warning(
            "Binance price check failed for %s (session: %s: %s)",
            crypto_name,
            type(exc).__name__,
            exc,
        )
        return False
    async with session_context as session:
        for quote in ("USDT", "RUB"):
            try:
                async with session.get(
                    f"https://api.binance.com/api/v3/ticker/price?symbol={crypto_name}{quote}",
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as response:
                    data = await response.json()
                    if data.get("price"):
                        return data["price"]
            except Exception as exc:
                logger.warning(
                    "Binance price check failed for %s%s (%s: %s)",
                    crypto_name,
                    quote,
                    type(exc).__name__,
                    exc,
                )
    return False
