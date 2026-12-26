"""Payment records and per-user P2P market settings."""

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


class PaymentsRepo:
    """See module docstring; methods are plain functions on the class (called via the DExecute facade)."""

    async def select_payments_method(id_user: int, _all: bool) -> tuple | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Payments).where(Models.Payments.id_user == id_user)
                )
                if _all:
                    user_payment = result.scalars().first()
                    if user_payment:
                        return UserPaymentInfo(
                            user_payment.payment_currency,
                            user_payment.payment_data,
                            user_payment.payment_method,
                            user_payment.payment_title,
                            user_payment.payment_type,
                            user_payment.id,
                        )

                if _all == False:
                    user_payment = result.fetchall()
                    return user_payment
            finally:
                await session.aclose()

    async def select_payment_info(id_user: int, _id: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Payments).where(
                        Models.Payments.id_user == id_user, Models.Payments.id == _id
                    )
                )
                payment_info = result.scalar_one_or_none()
                # `if result:` was always true (Result object); a deleted or
                # foreign payment id yields payment_info=None — return None.
                if payment_info is not None:
                    return PaymentsRepo._payment_info_of(payment_info)

            finally:
                await session.aclose()

    @staticmethod
    def _payment_info_of(row) -> PaymentInfo:
        return PaymentInfo(
            row.payment_title,
            row.payment_type,
            row.payment_currency,
            row.payment_method,
            row.payment_data,
        )

    async def select_payments_by_ids(id_user: int, payment_ids) -> dict:
        """{payment_id: PaymentInfo} for records owned by id_user.

        One IN query instead of a round-trip per payment method.
        Unknown or foreign ids are simply absent from the result.
        """
        ids = []
        for raw in payment_ids or []:
            try:
                ids.append(int(raw))
            except (TypeError, ValueError):
                continue
        if not ids:
            return {}
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Payments).where(
                    Models.Payments.id_user == id_user,
                    Models.Payments.id.in_(ids),
                )
            )
            return {
                row.id: PaymentsRepo._payment_info_of(row)
                for row in result.scalars().all()
            }

    async def select_user_p2p_market(id_user: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.P2PMarketUser).where(
                        Models.P2PMarketUser.id_user == id_user
                    )
                )
                p2p_user_market = result.scalars().first()

                if p2p_user_market:
                    return P2pMarketInfo(
                        p2p_user_market.agreement, p2p_user_market.currency_market
                    )

            finally:
                await session.aclose()

    async def add_user_p2p_market(
        id_user: int, agreement: bool, currency_p2p: str
    ) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.P2PMarketUser).values(
                        id_user=id_user,
                        agreement=agreement,
                        currency_market=currency_p2p,
                    )
                )
                await session.commit()
            finally:
                await session.aclose()

    async def update_p2p_currency(id_user: int, currency_p2p: str):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    update(Models.P2PMarketUser)
                    .where(Models.P2PMarketUser.id_user == id_user)
                    .values(currency_market=currency_p2p)
                )
                await session.commit()
            finally:
                await session.aclose()

    async def select_payments():
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.PaymentsAdmin))
                return result.fetchall()
            finally:
                await session.aclose()

    async def add_payments_admin(name: str, type_: str, currency: str) -> bool:
        """Insert a catalogue row; name/type already in 'en_ru' form."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.PaymentsAdmin).values(
                        name=name, type=type_, currency=currency
                    )
                )
                await session.commit()
                return True
            finally:
                await session.aclose()

    async def delete_payments_admin(payment_id: int) -> bool:
        """Remove a catalogue row by id; False when it does not exist."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    delete(Models.PaymentsAdmin).where(
                        Models.PaymentsAdmin.id == payment_id
                    )
                )
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def add_payments_user(
        id_user: int,
        payment_method: str,
        payment_type: str,
        payment_data: str,
        payment_title: None | str,
        payment_currency: str,
    ) -> None:

        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.Payments).values(
                        id_user=id_user,
                        payment_method=payment_method,
                        payment_type=payment_type,
                        payment_data=payment_data,
                        payment_title=payment_title,
                        payment_currency=payment_currency,
                    )
                )
                await session.commit()
            finally:
                await session.aclose()

    async def select_count_payments_user(id_user: int) -> int:
        """Number of the user's payment methods; 0 when they have none."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(func.count()).where(Models.Payments.id_user == id_user)
                )
                return int(result.scalar_one() or 0)
            finally:
                await session.aclose()

    async def update_payment_title(id_user: int, _id: int, payment_title: str) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    update(Models.Payments)
                    .where(
                        Models.Payments.id_user == id_user, Models.Payments.id == _id
                    )
                    .values(payment_title=payment_title)
                )
                await session.commit()
            finally:
                await session.aclose()

    async def delete_payment(id_user: int, _id: int) -> bool:
        """Delete a payment record unless an active order references it.

        Orders render payment details from the live record, so deleting a
        record used by a created/paid/disputed order would blank the deal
        screen mid-flight. Returns True only when a row was deleted.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                active = await session.execute(
                    select(Models.Orders.id).where(
                        Models.Orders.payment_id == _id,
                        Models.Orders.status.in_(ORDER_ACTIVE_STATUSES),
                        (Models.Orders.seller_id == id_user)
                        | (Models.Orders.buyer_id == id_user),
                    )
                )
                if active.first() is not None:
                    logger.warning(
                        "delete_payment refused: payment %s of user %s is "
                        "used by an active order",
                        _id,
                        id_user,
                    )
                    return False
                deleted = await session.execute(
                    delete(Models.Payments).where(
                        Models.Payments.id_user == id_user, Models.Payments.id == _id
                    )
                )
                await session.commit()
                return deleted.rowcount == 1
            finally:
                await session.aclose()
