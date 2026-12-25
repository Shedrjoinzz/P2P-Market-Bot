import asyncio
import logging

import aiohttp

from src.processing import data_processing as datapro

logger = logging.getLogger(__name__)


async def _fetch_one_price(session, part: str):
    try:
        async with session.get(
            f"https://api.binance.com/api/v3/ticker/price?symbol={part}",
            timeout=aiohttp.ClientTimeout(total=10),
        ) as response:
            data = await response.json()
            price = data.get("price")
            if price is None:
                # Binance error payload ({"code": .., "msg": ..}) for pairs
                # that do not exist; expected for many coin x fiat combos
                # (cross derivation covers them), so keep it at debug level.
                logger.debug("No Binance price for %s: %s", part, data)
                return None
            return data.get("symbol", part), float(price)
    except Exception as exc:
        # Compact one-liner (no traceback): when Binance is unreachable this
        # fires for every pair every cycle and would flood the log.
        logger.warning(
            "Failed to fetch price for %s (%s: %s)", part, type(exc).__name__, exc
        )
        return None


async def update_cryptocurrency_price(parts: list, session) -> dict:
    results = await asyncio.gather(*(_fetch_one_price(session, part) for part in parts))
    return {symbol: price for result in results if result for symbol, price in [result]}


_CROSS_QUOTES = ("RUB", "UAH", "EUR")


def derive_cross_rates(rates: dict, coins) -> dict:
    """Fill missing direct fiat pairs via USDT legs.

    Many coins have no direct RUB/UAH/EUR pair on Binance, only a USDT
    pair. Without derivation they are listed but unusable for ads in
    that currency (no stored rate -> "no rate" error at ad creation).
    Cross rate = coinUSDT * USDT<quote>; direct pairs always win and
    are never overwritten.
    """
    derived = dict(rates)
    for coin in coins:
        coin_usdt = rates.get(f"{coin}USDT")
        if coin_usdt is None:
            continue
        for quote in _CROSS_QUOTES:
            symbol = f"{coin}{quote}"
            if symbol in derived:
                continue
            usdt_quote = rates.get(f"USDT{quote}")
            if usdt_quote is not None:
                derived[symbol] = coin_usdt * usdt_quote
    return derived


async def while_method_update(flag):
    # One ClientSession for the task lifetime: the old code created (and
    # threw away) a fresh session — new connection pool + TLS handshake —
    # on every 10s cycle.
    async with aiohttp.ClientSession() as session:
        while flag:
            try:
                _listing_crypto = await datapro.processing_select_listing_crypto()
                _listpart_symbols = ("RUB", "USDT", "UAH", "EUR")
                new_parts = []
                if _listing_crypto:
                    for crypto in _listing_crypto:
                        for part in _listpart_symbols:
                            if crypto != part:  # skip nonsense pairs like USDTUSDT
                                new_parts.append(crypto + part)
                rates = await update_cryptocurrency_price(new_parts, session)
                rates = derive_cross_rates(rates, _listing_crypto or ())
                logger.debug("Updated rates: %s", rates)
                await datapro.processing_update_currency(rates)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Cryptocurrency rate update cycle failed; retrying after delay"
                )
            await asyncio.sleep(10)
