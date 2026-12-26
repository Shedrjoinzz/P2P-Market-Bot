import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from src.system import check_crypto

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

# Order state machine (see create_order/transition_order): created ->
# paid -> completed; created -> cancelled/expired (reservation undone);
# paid -> disputed (escrow frozen pending manual resolution).
ORDER_CREATED = "created"
ORDER_PAID = "paid"
ORDER_COMPLETED = "completed"
ORDER_CANCELLED = "cancelled"
ORDER_EXPIRED = "expired"
ORDER_DISPUTED = "disputed"
ORDER_ACTIVE_STATUSES = (ORDER_CREATED, ORDER_PAID, ORDER_DISPUTED)


def _to_decimal(value) -> Decimal | None:
    """Convert user/DB numeric input to a finite Decimal, or None if invalid."""
    if isinstance(value, bool):
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return dec if dec.is_finite() else None


async def _record_ledger(
    session, id_user, crypto, amount, reason, offer_id=None, idempotency_key=None
) -> None:
    """Append a ledger row inside the caller's transaction (signed amount)."""
    await session.execute(
        insert(Models.LedgerTransaction).values(
            id_user=id_user,
            crypto=crypto,
            amount=amount,
            reason=reason,
            offer_id=offer_id,
            idempotency_key=idempotency_key,
        )
    )


def _order_info(order) -> OrderInfo:
    return OrderInfo(
        order.id,
        order.offer_id,
        order.buyer_id,
        order.seller_id,
        order.status,
        order.type_order,
        order.crypto,
        order.currency,
        order.crypto_rate,
        order.count,
        order.amount_fiat,
        order.payment_id,
        order.time_deals,
        order.expires_at,
        order.created_at,
        order.updated_at,
    )


async def _credit_balance(session, id_user, crypto, amount_dec) -> bool:
    """Credit a balance inside the caller's transaction (update or insert)."""
    credited = await session.execute(
        update(Models.CryptoBalance)
        .where(
            Models.CryptoBalance.id_user == id_user,
            Models.CryptoBalance.crypto == crypto,
        )
        .values(balance=Models.CryptoBalance.balance + amount_dec)
    )
    if credited.rowcount == 1:
        return True
    await session.execute(
        insert(Models.CryptoBalance).values(
            id_user=id_user, crypto=crypto, balance=amount_dec
        )
    )
    return True


async def _debit_balance_conditional(session, id_user, crypto, amount_dec) -> bool:
    """Atomically debit if funds suffice; False on insufficient/missing row."""
    result = await session.execute(
        update(Models.CryptoBalance)
        .where(
            Models.CryptoBalance.id_user == id_user,
            Models.CryptoBalance.crypto == crypto,
            Models.CryptoBalance.balance >= amount_dec,
        )
        .values(balance=Models.CryptoBalance.balance - amount_dec)
    )
    return result.rowcount == 1


async def _has_active_orders(session, offer_id) -> bool:
    result = await session.execute(
        select(Models.Orders.id).where(
            Models.Orders.offer_id == offer_id,
            Models.Orders.status.in_(ORDER_ACTIVE_STATUSES),
        )
    )
    return result.first() is not None


async def _release_reservation(session, order) -> None:
    """Undo create_order's reservation inside the caller's transaction.

    Restores the offer's available volume; for buy offers also refunds the
    seller's escrow debit. Used by cancel and expiry transitions.
    """
    amount_dec = _to_decimal(order.count) or Decimal("0")
    if amount_dec <= 0:
        return
    restored = await session.execute(
        update(Models.Advertisement)
        .where(Models.Advertisement.id == order.offer_id)
        .values(count=Models.Advertisement.count + amount_dec)
    )
    if restored.rowcount == 0:
        logger.warning(
            "release_reservation: offer %s for order %s no longer exists",
            order.offer_id,
            order.id,
        )
    if order.type_order == "buy":
        await _credit_balance(session, order.seller_id, order.crypto, amount_dec)
        await _record_ledger(
            session,
            order.seller_id,
            order.crypto,
            amount_dec,
            "escrow_refund",
            offer_id=order.offer_id,
        )
    else:
        await _record_ledger(
            session,
            order.seller_id,
            order.crypto,
            Decimal("0"),
            "order_unreserved",
            offer_id=order.offer_id,
        )


class DExecute:
    async def is_user(id_user: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users).where(Models.Users.id_user == id_user)
                )
                user = result.scalar_one_or_none()
                if user:
                    return True
                return False
            finally:
                await session.aclose()

    async def select_user_all_info(id_user: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users).where(Models.Users.id_user == id_user)
                )
                user = result.scalar_one_or_none()

                if user:
                    return UserInfo(
                        user.id_user,
                        user.name,
                        user.lastname,
                        user.username,
                        user.positive_reviews,
                        user.negative_reviews,
                        user.date,
                        user.currency,
                        normalize_lang_code(user.lang_code),
                    )
            finally:
                await session.aclose()

    async def is_user_ban(id_user: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.BanSystem).where(Models.BanSystem.id_user == id_user)
                )
                user = result.scalar_one_or_none()

                if user:
                    return BanInfo(user.id_user, user.discription, user.date)
            finally:
                await session.aclose()

    async def add_new_user(args: tuple) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.Users).values(
                        id_user=args[0],
                        name=args[1],
                        lastname=args[2],
                        username=args[3],
                        positive_reviews=args[4],
                        negative_reviews=args[5],
                        date=args[6],
                        lang_code=normalize_lang_code(args[7]),
                        currency=args[8],
                    )
                )
                await session.commit()
                return True
            except IntegrityError:
                return False
            finally:
                await session.aclose()

    async def add_new_ref(args: tuple) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.RefSystem).values(
                        id_user=args[0], id_ref=args[1], date=args[2]
                    )
                )
                await session.commit()
                return True
            except IntegrityError:
                return False
            finally:
                await session.aclose()

    async def add_in_ban_user(id_user: int, discription: str, days: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.BanSystem).values(
                        id_user=id_user,
                        discription=discription,
                        date=datetime.now().date() + timedelta(days=days),
                    )
                )
                await session.commit()
                return True
            except IntegrityError:
                return False
            finally:
                await session.aclose()

    async def delete_in_ban_user(id_user: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    delete(Models.BanSystem).where(Models.BanSystem.id_user == id_user)
                )
                await session.commit()
            finally:
                await session.aclose()

    async def update_data_in_ban_user(
        id_user: int, discription: str, days: int
    ) -> bool:
        """Extend a ban: new expiry = max(existing expiry, today) + days.

        The old guard ``user.date <= user.date + timedelta(days=days)`` was
        always true for days >= 0 and simply re-based on the old date.
        Returns False if there is no ban row for the user.
        """
        if isinstance(days, bool) or not isinstance(days, int) or days < 0:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                select_date = await session.execute(
                    select(Models.BanSystem).where(Models.BanSystem.id_user == id_user)
                )
                user = select_date.scalar_one_or_none()
                if user is None:
                    return False
                today = datetime.now().date()
                current_expiry = user.date if user.date is not None else today
                new_expiry = max(current_expiry, today) + timedelta(days=days)
                await session.execute(
                    update(Models.BanSystem)
                    .where(Models.BanSystem.id_user == user.id_user)
                    .values(discription=discription, date=new_expiry)
                )
                await session.commit()
                return True
            finally:
                await session.aclose()

    async def update_crypto_balance(
        id_user: int, crypto: str, amount, method: bool = True
    ) -> bool:
        """Atomically debit (method=True) or credit (method=False) a balance.

        The debit is a single conditional UPDATE guarded by ``balance >= amount``,
        so concurrent debits cannot overdraw the account or lose an update
        (the previous read-modify-write with floats could do both).
        Returns False on insufficient funds / invalid amount / missing row (debit);
        a credit creates the balance row if it does not exist yet.
        """
        amount_dec = _to_decimal(amount)
        if amount_dec is None or amount_dec <= 0:
            return False

        pool = await create_session_pool()
        async with pool.begin() as session:
            if method:
                result = await session.execute(
                    update(Models.CryptoBalance)
                    .where(
                        Models.CryptoBalance.id_user == id_user,
                        Models.CryptoBalance.crypto == crypto,
                        Models.CryptoBalance.balance >= amount_dec,
                    )
                    .values(balance=Models.CryptoBalance.balance - amount_dec)
                )
                if result.rowcount == 1:
                    await _record_ledger(
                        session, id_user, crypto, -amount_dec, "balance_debit"
                    )
                    return True
                return False

            result = await session.execute(
                update(Models.CryptoBalance)
                .where(
                    Models.CryptoBalance.id_user == id_user,
                    Models.CryptoBalance.crypto == crypto,
                )
                .values(balance=Models.CryptoBalance.balance + amount_dec)
            )
            if result.rowcount == 1:
                await _record_ledger(
                    session, id_user, crypto, amount_dec, "balance_credit"
                )
                return True

            # No balance row yet: create it with the credited amount.
            try:
                await session.execute(
                    insert(Models.CryptoBalance).values(
                        id_user=id_user, crypto=crypto, balance=amount_dec
                    )
                )
            except IntegrityError:
                # A concurrent transaction created the row first; credit it instead.
                await session.rollback()
                result = await session.execute(
                    update(Models.CryptoBalance)
                    .where(
                        Models.CryptoBalance.id_user == id_user,
                        Models.CryptoBalance.crypto == crypto,
                    )
                    .values(balance=Models.CryptoBalance.balance + amount_dec)
                )
                if result.rowcount == 1:
                    await _record_ledger(
                        session, id_user, crypto, amount_dec, "balance_credit"
                    )
                    return True
                return False
            await _record_ledger(session, id_user, crypto, amount_dec, "balance_credit")
            return True

    async def update_currency(set_list: dict) -> None:
        """Bulk-upsert price rows: one SELECT plus executemany UPDATE/INSERT.

        The previous implementation issued a SELECT and an UPDATE or INSERT
        per symbol (80 statements for 40 symbols every 10s pricing cycle).
        """
        if not set_list:
            return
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

    async def select_all_balances(id_user: int) -> list:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.CryptoBalance).where(
                        Models.CryptoBalance.id_user == id_user
                    )
                )
                balaces = result.all()
                _list = []
                if balaces:
                    for i in balaces:
                        _list.append((i[0].crypto, i[0].balance))
                    return _list
            finally:
                await session.aclose()

    async def select_one_balance_user(id_user: int, crypto: str):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.CryptoBalance).where(
                        Models.CryptoBalance.id_user == id_user,
                        Models.CryptoBalance.crypto == crypto,
                    )
                )
                balance_user = result.scalar_one_or_none()
                if balance_user:
                    return balance_user.balance
                return None
            finally:
                await session.aclose()

    async def select_all_referrals(id_user: int) -> int:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(func.count(Models.RefSystem.id_user)).where(
                        Models.RefSystem.id_ref == id_user
                    )
                )
                referrals = result.scalar_one_or_none()
                if referrals:
                    return referrals
                return 0
            finally:
                await session.aclose()

    async def update_language_bot(id_user: int, lang_code: str) -> None:
        if normalize_lang_code(lang_code) != lang_code:
            # Refuse unsupported codes instead of poisoning the stored
            # language (every handler indexes _messages by it).
            logger.warning(
                "Refused unsupported lang_code %r for user %s", lang_code, id_user
            )
            return
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(lang_code=lang_code)
                )
                await session.commit()
            finally:
                await session.aclose()

    async def update_currency_user_bot(id_user: int, currency: str) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(currency=currency)
                )
                await session.commit()
            finally:
                await session.aclose()

    async def select_orders(type_add: str):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Orders).where(Models.Orders.type_order == type_add)
                )
                orders = result.scalar_one_or_none()
                if orders:
                    return orders
            finally:
                await session.aclose()

    async def add_advertisement(
        crypto: str,
        currency: str,
        crypto_rates: float,
        count,
        payment_method: str,
        amount_time: int,
        date,
        advertisement: bool,
        status: bool,
        id_user: int,
        type_add: str,
        limit_deals: list,
        idempotency_key: str | None = None,
    ) -> bool:
        """Create an advertisement, escrowing the seller's crypto for sell ads.

        For ``type_add == "sell"`` the amount is debited from the seller's
        balance in the *same transaction* as the insert, via a single
        conditional UPDATE (``balance >= count``). If the balance is
        insufficient or the balance row does not exist, nothing is inserted
        and False is returned — closing the race where several sell ads could
        be created against one balance (the debit used to be commented out
        in the handler). Buy ads are not debited: the buyer pays in fiat.

        Payment ids are stored as a JSON array and must all belong to the
        user. When ``idempotency_key`` is given, replaying the same creation
        (double-tap / Telegram redelivery) returns True without inserting or
        debiting again; the key is recorded in the ledger row written in the
        same transaction (``escrow_debit`` for sell, ``offer_created`` for buy).

        Returns True only if the advertisement row was committed (or the
        idempotent replay of an already-committed creation).
        """
        count_dec = _to_decimal(count)
        rate_dec = _to_decimal(crypto_rates)
        try:
            limit_min_dec = _to_decimal(limit_deals[0])
            limit_max_dec = _to_decimal(limit_deals[1])
        except (TypeError, IndexError, KeyError):
            return False
        if None in (count_dec, rate_dec, limit_min_dec, limit_max_dec):
            return False
        if (
            count_dec <= 0
            or rate_dec <= 0
            or limit_min_dec <= 0
            or limit_max_dec < limit_min_dec
        ):
            return False

        payment_ids = parse_payment_ids(payment_method)
        if not payment_ids:
            logger.warning(
                "add_advertisement rejected: no valid payment ids from user %s", id_user
            )
            return False

        pool = await create_session_pool()
        try:
            async with pool.begin() as session:
                if idempotency_key is not None:
                    existing = await session.execute(
                        select(Models.LedgerTransaction.id).where(
                            Models.LedgerTransaction.idempotency_key == idempotency_key
                        )
                    )
                    if existing.first() is not None:
                        logger.info(
                            "add_advertisement replay ignored (idempotency_key=%s)",
                            idempotency_key,
                        )
                        return True

                owned = await session.execute(
                    select(Models.Payments.id).where(
                        Models.Payments.id_user == id_user,
                        Models.Payments.id.in_(payment_ids),
                    )
                )
                if set(owned.scalars().all()) != set(payment_ids):
                    logger.warning(
                        "add_advertisement rejected: payment ids %s not owned by user %s",
                        payment_ids,
                        id_user,
                    )
                    return False

                if type_add == "sell":
                    debit = await session.execute(
                        update(Models.CryptoBalance)
                        .where(
                            Models.CryptoBalance.id_user == id_user,
                            Models.CryptoBalance.crypto == crypto,
                            Models.CryptoBalance.balance >= count_dec,
                        )
                        .values(balance=Models.CryptoBalance.balance - count_dec)
                    )
                    if debit.rowcount != 1:
                        return False

                inserted = await session.execute(
                    insert(Models.Advertisement)
                    .values(
                        crypto=crypto,
                        currency=currency,
                        crypto_rates=float(rate_dec),
                        count=count_dec,
                        payment_method=json.dumps(payment_ids),
                        amount_time=amount_time,
                        date=date,
                        advertisement=advertisement,
                        status=status,
                        id_user=id_user,
                        type_add=type_add,
                        limit_deals_min=float(limit_min_dec),
                        limit_deals_max=float(limit_max_dec),
                    )
                    .returning(Models.Advertisement.id)
                )
                new_offer_id = inserted.scalar_one()

                if type_add == "sell":
                    await _record_ledger(
                        session,
                        id_user,
                        crypto,
                        -count_dec,
                        "escrow_debit",
                        offer_id=new_offer_id,
                        idempotency_key=idempotency_key,
                    )
                else:
                    await _record_ledger(
                        session,
                        id_user,
                        crypto,
                        Decimal("0"),
                        "offer_created",
                        offer_id=new_offer_id,
                        idempotency_key=idempotency_key,
                    )
                return True
        except IntegrityError:
            # A concurrent submission carrying the same idempotency key won
            # the race (unique ledger key); the operation was already applied.
            if idempotency_key is not None:
                logger.warning(
                    "add_advertisement duplicate idempotency_key=%s; already applied",
                    idempotency_key,
                )
                return True
            logger.exception("add_advertisement integrity error")
            return False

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
                    return DExecute._payment_info_of(payment_info)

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
                row.id: DExecute._payment_info_of(row) for row in result.scalars().all()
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
                payments = result.fetchall()
                if payments:
                    return payments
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

    async def select_count_payments_user(id_user: int) -> int | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(func.count()).where(Models.Payments.id_user == id_user)
                )
                payments = result.scalar_one()
                if payments:
                    return payments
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

    async def select_advertisement_crypto(id_user: int, crypto: str) -> tuple | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Advertisement).where(
                        Models.Advertisement.id_user == id_user,
                        Models.Advertisement.crypto == crypto,
                    )
                )
                amount = result.scalars().first()
                if amount:
                    return AmountCryptoInfo(amount.count, amount.crypto)

            finally:
                await session.aclose()

    async def select_advertisement(id_user: int) -> tuple | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Advertisement)
                    .order_by(Models.Advertisement.id)
                    .where(Models.Advertisement.id_user == id_user)
                )
                advertisement = result.scalars().all()
                if advertisement:
                    return advertisement
            finally:
                await session.aclose()

    async def select_advertisement_user_method(
        crypto: str, currency: str, payment_method: str, type_add: str
    ) -> list | None:
        """Active offers matching a PaymentsAdmin (catalogue) method id.

        The buy/sell keyboards pass a PaymentsAdmin id, while advertisements
        store *user payment record* ids (JSON). The old implementation
        compared the catalogue id directly against those record ids —
        different tables, so it could never match. Bridge through Payments
        rows instead: a record matches when its stored method value
        identifies the catalogue entry. (Payments.payment_method is legacy
        free text — a localised method name — hence the candidate set.)
        """
        try:
            admin_id = int(payment_method)
        except (TypeError, ValueError):
            admin_id = payment_method
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                admin_result = await session.execute(
                    select(Models.PaymentsAdmin).where(
                        Models.PaymentsAdmin.id == admin_id
                    )
                )
                admin_row = admin_result.scalar_one_or_none()
                candidates = {str(admin_id)}
                if admin_row is not None and admin_row.name:
                    candidates.add(admin_row.name)
                    candidates.update(
                        part for part in admin_row.name.split("_") if part
                    )

                payment_ids_result = await session.execute(
                    select(Models.Payments.id).where(
                        Models.Payments.payment_method.in_(candidates)
                    )
                )
                user_payment_ids = set(payment_ids_result.scalars().all())
                if not user_payment_ids:
                    return None

                result = await session.execute(
                    select(Models.Advertisement)
                    .order_by(Models.Advertisement.id)
                    .where(
                        Models.Advertisement.crypto == crypto,
                        Models.Advertisement.currency == currency,
                        Models.Advertisement.type_add == type_add,
                        Models.Advertisement.advertisement.is_(True),
                    )
                )
                offers = result.scalars().all()
                matched = [
                    offer
                    for offer in offers
                    if user_payment_ids.intersection(
                        parse_payment_ids(offer.payment_method)
                    )
                ]
                if matched:
                    return matched
            finally:
                await session.aclose()

    async def select_order_by_max_sell() -> tuple | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Advertisement).order_by(
                        Models.Advertisement.crypto_rates
                    )
                )
                sell_rates_max = result.fetchall()
                if sell_rates_max:
                    return sell_rates_max
            finally:
                await session.aclose()

    async def select_count_create_type_crypto_advertisement(
        cryptocurreny: str,
    ) -> int | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(func.count())
                    .select_from(Models.Advertisement)
                    .where(Models.Advertisement.crypto == cryptocurreny)
                )
                count = result.scalar_one()
                return count or None
            finally:
                await session.aclose()

    async def select_crypto_ad_counts() -> dict:
        """{crypto: advertisement count} for every crypto, one GROUP BY query."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.crypto, func.count()).group_by(
                    Models.Advertisement.crypto
                )
            )
            return {crypto: count for crypto, count in result.all()}

    async def select_offer(id_offer: int, id_user: int | None = None) -> tuple | None:
        """Return the offer tuple, or None if it does not exist.

        When ``id_user`` is given the offer must also belong to that user
        (owner-scoped read; prevents enumerating other users' offers by id).
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                stmt = select(Models.Advertisement).where(
                    Models.Advertisement.id == id_offer
                )
                if id_user is not None:
                    stmt = stmt.where(Models.Advertisement.id_user == id_user)
                result = await session.execute(stmt)
                advertisement = result.scalar_one_or_none()
                if advertisement is not None:
                    return OfferInfo(
                        advertisement.id,
                        advertisement.crypto,
                        advertisement.currency,
                        advertisement.crypto_rates,
                        advertisement.count,
                        advertisement.payment_method,
                        advertisement.amount_time,
                        advertisement.date,
                        advertisement.advertisement,
                        advertisement.status,
                        advertisement.id_user,
                        advertisement.type_add,
                        advertisement.limit_deals_min,
                        advertisement.limit_deals_max,
                    )
            finally:
                await session.aclose()

    async def update_status_offer(
        id_user: int, id_offer: int, status_offer: bool
    ) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                logger.debug(
                    "update_status_offer user=%s offer=%s status=%s",
                    id_user,
                    id_offer,
                    status_offer,
                )
                await session.execute(
                    update(Models.Advertisement)
                    .where(
                        Models.Advertisement.id_user == id_user,
                        Models.Advertisement.id == id_offer,
                    )
                    .values(advertisement=status_offer)
                )
                await session.commit()
            finally:
                await session.aclose()

    async def update_crypto_rates_offer(
        id_user: int, id_offer: int, new_crypto_rate
    ) -> bool:
        """Update the offer rate; False on invalid rate or foreign/missing offer."""
        rate_dec = _to_decimal(new_crypto_rate)
        if rate_dec is None or rate_dec <= 0:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Advertisement)
                    .where(
                        Models.Advertisement.id_user == id_user,
                        Models.Advertisement.id == id_offer,
                    )
                    .values(crypto_rates=float(rate_dec))
                )
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def update_crypto_volume(
        id_user: int, id_offer: int, new_crypto_volume
    ) -> bool:
        """Change an offer's volume, settling the escrow difference atomically.

        For sell offers: increasing the volume debits the difference from the
        balance (conditional UPDATE, fails cleanly if insufficient), decreasing
        refunds the difference. Returns False if the offer does not exist /
        does not belong to the user / the extra escrow cannot be covered.
        """
        new_dec = _to_decimal(new_crypto_volume)
        if new_dec is None or new_dec <= 0:
            return False

        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement)
                .where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer,
                )
                .with_for_update()
            )
            offer = result.scalar_one_or_none()
            if offer is None:
                return False

            if await _has_active_orders(session, id_offer):
                logger.warning(
                    "update_crypto_volume refused: active orders on offer %s",
                    id_offer,
                )
                return False

            delta = Decimal("0")
            if offer.type_add == "sell":
                old_dec = _to_decimal(offer.count)
                if old_dec is None:
                    return False
                delta = new_dec - old_dec
                if delta > 0:
                    debit = await session.execute(
                        update(Models.CryptoBalance)
                        .where(
                            Models.CryptoBalance.id_user == id_user,
                            Models.CryptoBalance.crypto == offer.crypto,
                            Models.CryptoBalance.balance >= delta,
                        )
                        .values(balance=Models.CryptoBalance.balance - delta)
                    )
                    if debit.rowcount != 1:
                        return False
                elif delta < 0:
                    refund = -delta
                    credited = await session.execute(
                        update(Models.CryptoBalance)
                        .where(
                            Models.CryptoBalance.id_user == id_user,
                            Models.CryptoBalance.crypto == offer.crypto,
                        )
                        .values(balance=Models.CryptoBalance.balance + refund)
                    )
                    if credited.rowcount == 0:
                        await session.execute(
                            insert(Models.CryptoBalance).values(
                                id_user=id_user, crypto=offer.crypto, balance=refund
                            )
                        )

            result = await session.execute(
                update(Models.Advertisement)
                .where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer,
                )
                .values(count=new_dec)
            )
            if result.rowcount != 1:
                return False
            if offer.type_add == "sell" and delta != 0:
                await _record_ledger(
                    session,
                    id_user,
                    offer.crypto,
                    -delta,
                    "escrow_adjust",
                    offer_id=id_offer,
                )
            return True

    async def update_crypto_limit(
        id_user: int, id_offer: int, new_min_limit, new_max_limit
    ) -> bool:
        """Update deal limits; False on invalid range or foreign/missing offer."""
        min_dec = _to_decimal(new_min_limit)
        max_dec = _to_decimal(new_max_limit)
        if min_dec is None or max_dec is None or min_dec <= 0 or max_dec < min_dec:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Advertisement)
                    .where(
                        Models.Advertisement.id_user == id_user,
                        Models.Advertisement.id == id_offer,
                    )
                    .values(
                        limit_deals_min=float(min_dec), limit_deals_max=float(max_dec)
                    )
                )
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def update_crypto_payment(id_user: int, id_offer: int, new_payment) -> bool:
        """Update payment methods (stored as a JSON id array).

        False on empty/invalid value, payment ids not owned by the user,
        or a foreign/missing offer. Legacy CSV strings are still accepted
        and normalised to JSON.
        """
        payment_ids = parse_payment_ids(new_payment)
        if not payment_ids:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                owned = await session.execute(
                    select(Models.Payments.id).where(
                        Models.Payments.id_user == id_user,
                        Models.Payments.id.in_(payment_ids),
                    )
                )
                if set(owned.scalars().all()) != set(payment_ids):
                    logger.warning(
                        "update_crypto_payment rejected: payment ids %s not owned by user %s",
                        payment_ids,
                        id_user,
                    )
                    return False
                result = await session.execute(
                    update(Models.Advertisement)
                    .where(
                        Models.Advertisement.id_user == id_user,
                        Models.Advertisement.id == id_offer,
                    )
                    .values(payment_method=json.dumps(payment_ids))
                )
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def update_crypto_time(id_user: int, id_offer: int, new_time) -> bool:
        """Update deal time (whole minutes > 0); False if invalid or foreign/missing."""
        time_dec = _to_decimal(new_time)
        if time_dec is None or time_dec <= 0 or time_dec != int(time_dec):
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Advertisement)
                    .where(
                        Models.Advertisement.id_user == id_user,
                        Models.Advertisement.id == id_offer,
                    )
                    .values(amount_time=int(time_dec))
                )
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def delete_offer(id_user: int, id_offer: int) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    delete(Models.Advertisement).where(
                        Models.Advertisement.id_user == id_user,
                        Models.Advertisement.id == id_offer,
                    )
                )
                await session.commit()
            finally:
                await session.aclose()

    async def delete_offer_with_refund(id_user: int, id_offer: int) -> bool:
        """Delete an offer and refund its escrow in one transaction.

        Only sell offers hold escrow (debited at creation), so only they are
        refunded — the old handler credited the full volume for *every*
        deleted offer, including buy ads that were never debited.
        Returns False (no refund, no delete) if the offer is missing or
        belongs to another user; a repeated delete is therefore a no-op
        instead of minting money twice.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement)
                .where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer,
                )
                .with_for_update()
            )
            offer = result.scalar_one_or_none()
            if offer is None:
                return False

            if await _has_active_orders(session, id_offer):
                logger.warning(
                    "delete_offer_with_refund refused: active orders on offer %s",
                    id_offer,
                )
                return False

            if offer.type_add == "sell":
                amount = _to_decimal(offer.count) or Decimal("0")
                if amount > 0:
                    credited = await session.execute(
                        update(Models.CryptoBalance)
                        .where(
                            Models.CryptoBalance.id_user == id_user,
                            Models.CryptoBalance.crypto == offer.crypto,
                        )
                        .values(balance=Models.CryptoBalance.balance + amount)
                    )
                    if credited.rowcount == 0:
                        await session.execute(
                            insert(Models.CryptoBalance).values(
                                id_user=id_user, crypto=offer.crypto, balance=amount
                            )
                        )

            deleted = await session.execute(
                delete(Models.Advertisement).where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer,
                )
            )
            if deleted.rowcount != 1:
                return False
            if offer.type_add == "sell":
                refund_amount = _to_decimal(offer.count) or Decimal("0")
                if refund_amount > 0:
                    await _record_ledger(
                        session,
                        id_user,
                        offer.crypto,
                        refund_amount,
                        "escrow_refund",
                        offer_id=id_offer,
                    )
            return True

    async def create_order(
        offer_id: int,
        actor_id: int,
        amount,
        payment_id,
        idempotency_key: str | None = None,
    ) -> OrderInfo | None:
        """Create a deal against an offer, reserving its volume atomically.

        Roles follow the crypto side: for ``sell`` offers the offer owner is
        the seller (escrow already held since ad creation) and the actor is
        the buyer; for ``buy`` offers the owner is the buyer and the actor
        (seller) is escrow-debited here. The fiat account used is always a
        payment record of the *seller* (the fiat receiver): the offer
        owner for sell offers, the accepting actor for buy offers.
        Volume is
        reserved by a conditional decrement of the offer count under a row
        lock, so two simultaneous accepts cannot oversell. Returns the
        created order, the existing order on idempotent replay, or None.
        """
        amount_dec = _to_decimal(amount)
        if amount_dec is None or amount_dec <= 0:
            logger.warning("create_order rejected: invalid amount %r", amount)
            return None
        try:
            payment_id_int = int(payment_id)
        except (TypeError, ValueError):
            logger.warning("create_order rejected: invalid payment id %r", payment_id)
            return None

        pool = await create_session_pool()
        try:
            async with pool.begin() as session:
                if idempotency_key is not None:
                    found = await session.execute(
                        select(Models.Orders).where(
                            Models.Orders.idempotency_key == idempotency_key
                        )
                    )
                    existing_order = found.scalar_one_or_none()
                    if existing_order is not None:
                        logger.info(
                            "create_order replay ignored (idempotency_key=%s)",
                            idempotency_key,
                        )
                        return _order_info(existing_order)

                offer_res = await session.execute(
                    select(Models.Advertisement)
                    .where(Models.Advertisement.id == offer_id)
                    .with_for_update()
                )
                offer = offer_res.scalar_one_or_none()
                if offer is None or not offer.advertisement:
                    logger.warning(
                        "create_order rejected: offer %s missing or inactive",
                        offer_id,
                    )
                    return None

                if offer.type_add == "sell":
                    seller_id, buyer_id = offer.id_user, actor_id
                elif offer.type_add == "buy":
                    buyer_id, seller_id = offer.id_user, actor_id
                else:
                    logger.warning(
                        "create_order rejected: unknown offer type %r", offer.type_add
                    )
                    return None
                if buyer_id == seller_id:
                    logger.warning(
                        "create_order rejected: actor %s owns offer %s",
                        actor_id,
                        offer_id,
                    )
                    return None

                available = _to_decimal(offer.count)
                if available is None or amount_dec > available:
                    logger.warning(
                        "create_order rejected: amount %s exceeds available %s "
                        "on offer %s",
                        amount_dec,
                        available,
                        offer_id,
                    )
                    return None

                rate_dec = _to_decimal(offer.crypto_rates) or Decimal("0")
                min_limit = _to_decimal(offer.limit_deals_min) or Decimal("0")
                max_limit = _to_decimal(offer.limit_deals_max) or Decimal("0")
                fiat_amount = amount_dec * rate_dec
                if (
                    rate_dec <= 0
                    or fiat_amount < min_limit
                    or (max_limit > 0 and fiat_amount > max_limit)
                ):
                    logger.warning(
                        "create_order rejected: fiat %s outside limits "
                        "[%s, %s] on offer %s",
                        fiat_amount,
                        min_limit,
                        max_limit,
                        offer_id,
                    )
                    return None

                payment_res = await session.execute(
                    select(Models.Payments).where(
                        Models.Payments.id == payment_id_int,
                        Models.Payments.id_user == seller_id,
                    )
                )
                if payment_res.scalar_one_or_none() is None:
                    logger.warning(
                        "create_order rejected: payment %s not owned by seller %s",
                        payment_id_int,
                        seller_id,
                    )
                    return None

                if offer.type_add == "buy":
                    if not await _debit_balance_conditional(
                        session, seller_id, offer.crypto, amount_dec
                    ):
                        logger.warning(
                            "create_order rejected: seller %s lacks escrow funds",
                            seller_id,
                        )
                        return None

                reserved = await session.execute(
                    update(Models.Advertisement)
                    .where(
                        Models.Advertisement.id == offer_id,
                        Models.Advertisement.count >= amount_dec,
                    )
                    .values(count=Models.Advertisement.count - amount_dec)
                )
                if reserved.rowcount != 1:
                    # The escrow debit above (buy offers) must not survive a
                    # failed reservation: returning inside pool.begin() would
                    # commit the partial transaction, so roll back explicitly.
                    await session.rollback()
                    logger.warning(
                        "create_order rejected: reservation race on offer %s",
                        offer_id,
                    )
                    return None

                minutes = (
                    offer.amount_time
                    if isinstance(offer.amount_time, int) and offer.amount_time > 0
                    else 15
                )
                inserted = await session.execute(
                    insert(Models.Orders)
                    .values(
                        id_user=buyer_id,
                        offer_id=offer_id,
                        buyer_id=buyer_id,
                        seller_id=seller_id,
                        status=ORDER_CREATED,
                        idempotency_key=idempotency_key,
                        type_order=offer.type_add,
                        crypto=offer.crypto,
                        currency=offer.currency,
                        payment_method=str(payment_id_int),
                        payment_id=payment_id_int,
                        crypto_rate=float(rate_dec),
                        count=amount_dec,
                        amount_fiat=amount_dec * rate_dec,
                        time_deals=minutes,
                        expires_at=datetime.now(timezone.utc)
                        + timedelta(minutes=minutes),
                    )
                    .returning(Models.Orders.id)
                )
                new_order_id = inserted.scalar_one()

                if offer.type_add == "buy":
                    await _record_ledger(
                        session,
                        seller_id,
                        offer.crypto,
                        -amount_dec,
                        "order_escrow_debit",
                        offer_id=offer_id,
                        idempotency_key=idempotency_key,
                    )
                else:
                    await _record_ledger(
                        session,
                        seller_id,
                        offer.crypto,
                        Decimal("0"),
                        "order_reserved",
                        offer_id=offer_id,
                        idempotency_key=idempotency_key,
                    )

                created = await session.scalar(
                    select(Models.Orders).where(Models.Orders.id == new_order_id)
                )
                return _order_info(created)
        except IntegrityError:
            if idempotency_key is None:
                logger.exception("create_order integrity error")
                return None
            logger.warning(
                "create_order duplicate idempotency_key=%s; already applied",
                idempotency_key,
            )
            async with pool.begin() as session:
                found = await session.execute(
                    select(Models.Orders).where(
                        Models.Orders.idempotency_key == idempotency_key
                    )
                )
                existing_order = found.scalar_one_or_none()
                return _order_info(existing_order) if existing_order else None

    async def transition_order(order_id: int, actor_id: int, action: str) -> bool:
        """Move an order through its state machine with role checks.

        confirm_payment: buyer, created -> paid (fiat sent).
        confirm_receipt: seller, paid -> completed (escrow released to buyer).
        cancel: buyer or seller, created -> cancelled (reservation undone).
        dispute: buyer or seller, paid -> disputed (escrow frozen; manual
        resolution happens outside the bot).
        """
        transitions = {
            "confirm_payment": (ORDER_CREATED, ORDER_PAID, "buyer"),
            "confirm_receipt": (ORDER_PAID, ORDER_COMPLETED, "seller"),
            "cancel": (ORDER_CREATED, ORDER_CANCELLED, "any"),
            "dispute": (ORDER_PAID, ORDER_DISPUTED, "any"),
        }
        spec = transitions.get(action)
        if spec is None:
            logger.warning("transition_order: unknown action %r", action)
            return False
        from_status, to_status, role = spec

        pool = await create_session_pool()
        async with pool.begin() as session:
            res = await session.execute(
                select(Models.Orders)
                .where(Models.Orders.id == order_id)
                .with_for_update()
            )
            order = res.scalar_one_or_none()
            if order is None:
                return False
            if role == "buyer" and actor_id != order.buyer_id:
                logger.warning(
                    "transition_order denied: user %s is not buyer of order %s",
                    actor_id,
                    order_id,
                )
                return False
            if role == "seller" and actor_id != order.seller_id:
                logger.warning(
                    "transition_order denied: user %s is not seller of order %s",
                    actor_id,
                    order_id,
                )
                return False
            if role == "any" and actor_id not in (order.buyer_id, order.seller_id):
                logger.warning(
                    "transition_order denied: user %s is not a party of order %s",
                    actor_id,
                    order_id,
                )
                return False
            if order.status != from_status:
                logger.warning(
                    "transition_order denied: order %s is %s, action %s needs %s",
                    order_id,
                    order.status,
                    action,
                    from_status,
                )
                return False
            if action == "confirm_payment" and order.expires_at is not None:
                expires_at = order.expires_at
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at <= datetime.now(timezone.utc):
                    logger.warning(
                        "transition_order denied: order %s already expired",
                        order_id,
                    )
                    return False

            updated = await session.execute(
                update(Models.Orders)
                .where(
                    Models.Orders.id == order_id,
                    Models.Orders.status == from_status,
                )
                .values(status=to_status)
            )
            if updated.rowcount != 1:
                return False

            if action == "confirm_receipt":
                amount_dec = _to_decimal(order.count) or Decimal("0")
                if amount_dec > 0:
                    await _credit_balance(
                        session, order.buyer_id, order.crypto, amount_dec
                    )
                    await _record_ledger(
                        session,
                        order.buyer_id,
                        order.crypto,
                        amount_dec,
                        "escrow_release",
                        offer_id=order.offer_id,
                    )
            elif action == "cancel":
                await _release_reservation(session, order)
            return True

    async def select_disputed_orders() -> list:
        """All orders frozen in dispute, oldest first (admin queue)."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Orders)
                .where(Models.Orders.status == ORDER_DISPUTED)
                .order_by(Models.Orders.id)
            )
            return [_order_info(order) for order in result.scalars().all()]

    async def resolve_dispute(order_id: int, outcome: str) -> OrderInfo | None:
        """Resolve a disputed order (admin action, authorized by caller).

        outcome ``release``: escrow credited to the buyer (like
        confirm_receipt), status completed. outcome ``refund``: the
        reservation is undone like a cancel (volume restored to the
        offer; for buy offers the seller's escrow debit is refunded),
        status cancelled. Returns the updated order, or None when the
        order is not disputed (or the outcome is unknown).
        """
        if outcome not in ("release", "refund"):
            logger.warning("resolve_dispute: unknown outcome %r", outcome)
            return None
        to_status = ORDER_COMPLETED if outcome == "release" else ORDER_CANCELLED

        pool = await create_session_pool()
        async with pool.begin() as session:
            res = await session.execute(
                select(Models.Orders)
                .where(Models.Orders.id == order_id)
                .with_for_update()
            )
            order = res.scalar_one_or_none()
            if order is None or order.status != ORDER_DISPUTED:
                logger.warning(
                    "resolve_dispute denied: order %s is not disputed",
                    order_id,
                )
                return None
            updated = await session.execute(
                update(Models.Orders)
                .where(
                    Models.Orders.id == order_id,
                    Models.Orders.status == ORDER_DISPUTED,
                )
                .values(status=to_status)
            )
            if updated.rowcount != 1:
                return None
            if outcome == "release":
                amount_dec = _to_decimal(order.count) or Decimal("0")
                if amount_dec > 0:
                    await _credit_balance(
                        session, order.buyer_id, order.crypto, amount_dec
                    )
                    await _record_ledger(
                        session,
                        order.buyer_id,
                        order.crypto,
                        amount_dec,
                        "escrow_release",
                        offer_id=order.offer_id,
                    )
            else:
                await _release_reservation(session, order)
            fresh = await session.scalar(
                select(Models.Orders).where(Models.Orders.id == order_id)
            )
            return _order_info(fresh)

    async def expire_orders(limit: int = 100) -> list:
        """Expire unpaid orders past their deadline and undo reservations.

        Returns the orders expired by this sweep (for notifications).
        Comparisons are normalized in Python because SQLite stores naive
        datetimes while Postgres returns aware ones.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            res = await session.execute(
                select(Models.Orders)
                .where(
                    Models.Orders.status == ORDER_CREATED,
                    Models.Orders.expires_at.is_not(None),
                )
                .order_by(Models.Orders.expires_at)
                .limit(limit * 2)
            )
            candidates = res.scalars().all()
            now = datetime.now(timezone.utc)
            due_ids = []
            for order in candidates:
                expires_at = order.expires_at
                if expires_at is None:
                    continue
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at <= now:
                    due_ids.append(order.id)
                if len(due_ids) >= limit:
                    break

            expired = []
            for order_id in due_ids:
                one = await session.execute(
                    select(Models.Orders)
                    .where(Models.Orders.id == order_id)
                    .with_for_update()
                )
                order = one.scalar_one_or_none()
                if order is None or order.status != ORDER_CREATED:
                    continue
                updated = await session.execute(
                    update(Models.Orders)
                    .where(
                        Models.Orders.id == order_id,
                        Models.Orders.status == ORDER_CREATED,
                    )
                    .values(status=ORDER_EXPIRED)
                )
                if updated.rowcount == 1:
                    await _release_reservation(session, order)
                    fresh = await session.scalar(
                        select(Models.Orders).where(Models.Orders.id == order_id)
                    )
                    expired.append(_order_info(fresh))
            return expired

    async def select_order(
        order_id: int, id_user: int | None = None
    ) -> OrderInfo | None:
        """Return the order tuple, or None if missing (or not a party)."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            stmt = select(Models.Orders).where(Models.Orders.id == order_id)
            if id_user is not None:
                stmt = stmt.where(
                    (Models.Orders.buyer_id == id_user)
                    | (Models.Orders.seller_id == id_user)
                )
            result = await session.execute(stmt)
            order = result.scalar_one_or_none()
            if order is not None:
                return _order_info(order)

    async def select_user_orders(id_user: int) -> list:
        """All orders where the user is buyer or seller, newest first."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Orders)
                .where(
                    (Models.Orders.buyer_id == id_user)
                    | (Models.Orders.seller_id == id_user),
                    Models.Orders.status != "legacy",
                )
                .order_by(Models.Orders.id.desc())
            )
            return [_order_info(order) for order in result.scalars().all()]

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
