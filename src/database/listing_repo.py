"""Coin listing registry and Binance rate storage."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from src.system import check_crypto

from ._common import (
    ORDER_ACTIVE_STATUSES,
    ORDER_CANCELLED,
    ORDER_COMPLETED,
    ORDER_CREATED,
    ORDER_DISPUTED,
    ORDER_EXPIRED,
    ORDER_PAID,
    _credit_balance,
    _debit_balance_conditional,
    _has_active_orders,
    _order_info,
    _record_ledger,
    _release_reservation,
    _to_decimal,
)
from .dbsession import create_session_pool
from .model import (
    AmountCryptoInfo,
    BanInfo,
    ListingInfo,
    Models,
    OfferInfo,
    OrderInfo,
    P2pMarketInfo,
    PaymentInfo,
    UserInfo,
    UserPaymentInfo,
    normalize_lang_code,
    parse_payment_ids,
)

logger = logging.getLogger(__name__)


class ListingRepo:
    """See module docstring; methods are plain functions on the class (called via the DExecute facade)."""

    async def update_currency(set_list: dict) -> None:
        """Bulk-upsert price rows: one SELECT plus executemany UPDATE/INSERT.

        The previous implementation issued a SELECT and an UPDATE or INSERT
        per symbol (80 statements for 40 symbols every 10s pricing cycle).
        """
        if not set_list:
            return
        set_list = {
            name: (_to_decimal(price) or Decimal("0"))
            for name, price in set_list.items()
        }
        pool = await create_session_pool()
        async with pool.begin() as session:
            existing = set(
                (
                    await session.execute(
                        select(Models.CryptocurrencyRates.crypto).where(
                            Models.CryptocurrencyRates.crypto.in_(set_list)
                        )
                    )
                )
                .scalars()
                .all()
            )
            updates = [
                {"symbol": name, "new_price": price}
                for name, price in set_list.items()
                if name in existing
            ]
            inserts = [
                {"symbol": name, "new_price": price}
                for name, price in set_list.items()
                if name not in existing
            ]
            if updates:
                # Core table statement: the ORM bulk-update path insists on
                # primary-key-addressed rows; we address by the unique
                # `crypto` column instead and want plain executemany.
                rates_table = Models.CryptocurrencyRates.__table__
                await session.execute(
                    update(rates_table)
                    .where(rates_table.c.crypto == bindparam("symbol"))
                    .values(price=bindparam("new_price")),
                    updates,
                )
            if inserts:
                await session.execute(
                    insert(Models.CryptocurrencyRates).values(
                        crypto=bindparam("symbol"), price=bindparam("new_price")
                    ),
                    inserts,
                )

    async def select_listing_crypto() -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Listing).where(Models.Listing.status == True)
                )
                _cryptoname = result.all()
                _list = []
                if _cryptoname:
                    for i in _cryptoname:
                        _list.append(i[0].name)
                    return _list
            finally:
                await session.aclose()

    async def add_listing_crypto(name) -> bool:
        name = str(name).strip().upper()
        if not name:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Listing.name).where(Models.Listing.name == name)
                )  # берём имя криптовалюты для проверки
                is_cryptoname = result.scalars().first()
                if is_cryptoname:  # если есть криптовалюта в бд то НЕ добавляем
                    return False
                currenc = await check_crypto.check_current(
                    name
                )  # Если её нет в бд то проверяем на валидность отправляя запрос {name}RUB по API Binance
                if (
                    currenc
                ):  # если вернул курс криптовалюты в RUB то подтверждаем что он валидный и добавляем в бд
                    await session.execute(
                        insert(Models.Listing).values(
                            name=name, date=datetime.now().date(), status=True
                        )
                    )
                    await session.commit()
                    return True  # если всё прошло успешно
                return False  # если не прошло проверку на валидность и т.п
            finally:
                await session.aclose()  # закрываем ассинхронную сессию

    async def update_listing_status(name: str, status: bool) -> bool:
        """Enable/disable a listed coin; False if the coin is not listed."""
        name = str(name).strip().upper()
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                update(Models.Listing)
                .where(Models.Listing.name == name)
                .values(status=status)
            )
            return result.rowcount == 1

    async def select_all_listing_crypto() -> list:
        """Every listing row (including disabled), for the admin screen."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Listing).order_by(Models.Listing.name)
            )
            return [
                ListingInfo(row.name, row.status, row.date)
                for row in result.scalars().all()
            ]

    async def select_all_crypto_rates() -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(
                        Models.CryptocurrencyRates.crypto,
                        Models.CryptocurrencyRates.price,
                    )
                )
                crypto_rates = result.fetchall()
                if crypto_rates:
                    return crypto_rates

            finally:
                await session.aclose()

    async def select_one_crypto_rates(cryptocurrency_rate):
        """Return the stored price, or None if the symbol is not in the table yet.

        scalar_one() used to raise NoResultFound for a not-yet-listed symbol,
        crashing the handler; callers must handle None.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.CryptocurrencyRates.price).where(
                        Models.CryptocurrencyRates.crypto == cryptocurrency_rate
                    )
                )
                return result.scalar_one_or_none()

            finally:
                await session.aclose()

    async def select_limitations_crypto(name: str) -> tuple | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.LimitationsCrypto).where(
                        Models.LimitationsCrypto.name == name
                    )
                )
                limits = result.scalars().first()
                if limits:
                    return limits.limit_buy, limits.limit_sell
            finally:
                await session.aclose()
