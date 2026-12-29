import asyncio
import logging
import math

import aiohttp

from src.database.dbase import DExecute

logger = logging.getLogger(__name__)


def _parse_positive_float(value):
    """Finite float > 0 from an exchange payload field, or None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) and price > 0 else None


def _median_price(values):
    """Median of the usable source prices, or None when there are none.

    A median (not a mean) keeps one spiky/stale venue from dragging the
    reference rate: with Binance + Bybit + OKX the middle quote wins.
    """
    prices = sorted(p for p in (_parse_positive_float(v) for v in values) if p)
    if not prices:
        return None
    mid = len(prices) // 2
    if len(prices) % 2:
        return prices[mid]
    return (prices[mid - 1] + prices[mid]) / 2


async def _fetch_json(session, url):
    """GET + JSON from a public exchange API; None on any failure.

    Source failures are expected (geo-blocks, delisted symbols, rate
    limits) and degrade to the remaining sources, so they stay at debug
    level instead of flooding the log every 10s cycle.
    """
    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as response:
            return await response.json()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug(
            "Price source fetch failed for %s (%s: %s)", url, type(exc).__name__, exc
        )
        return None


async def _fetch_one_price(session, part: str):
    """Binance spot last price for one symbol -> (symbol, price) | None."""
    data = await _fetch_json(
        session,
        f"https://api.binance.com/api/v3/ticker/price?symbol={part}",
    )
    if not isinstance(data, dict):
        return None
    price = _parse_positive_float(data.get("price"))
    if price is None:
        # Binance error payload ({"code": .., "msg": ..}) for pairs that
        # do not exist; expected for many coin x fiat combos (cross
        # derivation covers them), so keep it at debug level.
        logger.debug("No Binance price for %s: %s", part, data)
        return None
    return data.get("symbol", part), price


async def _fetch_bybit_price(session, symbol: str):
    """Bybit v5 spot last price for a USDT symbol -> (symbol, price) | None."""
    data = await _fetch_json(
        session,
        f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={symbol}",
    )
    if not isinstance(data, dict) or data.get("retCode") not in (0, "0"):
        return None
    rows = (data.get("result") or {}).get("list") or []
    if not rows:
        return None
    price = _parse_positive_float(rows[0].get("lastPrice"))
    return (symbol, price) if price is not None else None


async def _fetch_okx_price(session, symbol: str):
    """OKX v5 spot last price for a USDT symbol -> (symbol, price) | None."""
    inst_id = f"{symbol[:-4]}-USDT" if symbol.endswith("USDT") else symbol
    data = await _fetch_json(
        session,
        f"https://www.okx.com/api/v5/market/ticker?instId={inst_id}",
    )
    if not isinstance(data, dict) or data.get("code") != "0":
        return None
    rows = data.get("data") or []
    if not rows:
        return None
    price = _parse_positive_float(rows[0].get("last"))
    return (symbol, price) if price is not None else None


async def _fetch_median_usdt_price(session, symbol: str):
    """Median last price across Binance/Bybit/OKX for one USDT pair.

    A single venue's last trade can be stale or spiky (thin books,
    brief outages); the median of three independent spot markets is
    the reference rate CryptoBot-style bots effectively show. Any
    source may fail/be geo-blocked — the remaining quotes still price
    the coin, and Binance alone remains a valid fallback.
    """
    results = await asyncio.gather(
        _fetch_one_price(session, symbol),
        _fetch_bybit_price(session, symbol),
        _fetch_okx_price(session, symbol),
    )
    median = _median_price(
        price for result in results if result for _, price in [result]
    )
    return (symbol, median) if median is not None else None


async def update_cryptocurrency_price(parts: list, session) -> dict:
    """Fetch prices for the requested symbols.

    ``coinUSDT`` legs (the liquid reference leg for every fiat cross)
    are priced as the median across Binance/Bybit/OKX. Direct fiat
    pairs (``coinRUB`` etc. and the ``USDT<quote>`` legs) keep the
    Binance quote: they are only a fallback when a cross leg is
    missing (see derive_cross_rates).
    """

    async def _fetch_part(part):
        if part.endswith("USDT") and part != "USDTUSDT":
            return await _fetch_median_usdt_price(session, part)
        return await _fetch_one_price(session, part)

    results = await asyncio.gather(*(_fetch_part(part) for part in parts))
    return {symbol: price for result in results if result for symbol, price in [result]}


_CROSS_QUOTES = ("RUB", "UAH", "EUR")


def derive_cross_rates(rates: dict, coins) -> dict:
    """Price fiat pairs through the liquid USDT legs when available.

    Many coins have no direct RUB/UAH/EUR pair on Binance, only a USDT
    pair. Without derivation they are listed but unusable for ads in
    that currency (no stored rate -> "no rate" error at ad creation).
    Cross rate = coinUSDT * USDT<quote>. When both USDT legs are fresh
    they win over a direct fiat pair: thin direct pairs (notably RUB)
    can keep printing a stale last-trade price for months, which is how
    a coin could display an old rate long after the USDT market moved.
    A direct pair is kept only when a cross leg is missing.
    """
    derived = dict(rates)
    for coin in coins:
        coin_usdt = rates.get(f"{coin}USDT")
        if coin_usdt is None:
            continue
        for quote in _CROSS_QUOTES:
            symbol = f"{coin}{quote}"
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
                _listing_crypto = await DExecute.select_listing_crypto()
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
                await DExecute.update_currency(rates)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Cryptocurrency rate update cycle failed; retrying after delay"
                )
            await asyncio.sleep(10)
