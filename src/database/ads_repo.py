"""Advertisements (offers): creation, reads, edits, deletion."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, delete, func, insert, or_, select, update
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
    RATE_PREMIUM_MAX_PERCENT,
    RATE_PREMIUM_MIN_PERCENT,
    RATE_TYPE_FIXED,
    RATE_TYPE_FLOATING,
    _credit_balance,
    _debit_balance_conditional,
    _effective_offer_rate,
    _has_active_orders,
    _market_rate_key,
    _normalize_rate_type,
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


def _offer_has_sellable_volume(offer, rates_map=None) -> bool:
    """True when the remaining volume can still satisfy one minimum order.

    A partially sold ad can be left with dust whose fiat value is below
    its own minimum limit (e.g. 0.44 GRAM vs a 100 RUB minimum): no buyer
    can ever order from it, so it must disappear from the market list.
    Missing/invalid numbers keep the offer visible (legacy tolerance).
    Floating ads are valued at their current effective rate.
    """
    count = _to_decimal(offer.count)
    rate = _effective_offer_rate(offer, rates_map)
    min_limit = _to_decimal(offer.limit_deals_min)
    if None in (count, rate, min_limit) or min_limit <= 0:
        return True
    return count * rate >= min_limit


class AdsRepo:
    """See module docstring; methods are plain functions on the class (called via the DExecute facade)."""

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
        terms: str | None = None,
        rate_type: str | None = None,
        rate_premium=None,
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
        terms_text = str(terms).strip()[:1000] if terms else None
        if terms_text == "":
            terms_text = None
        normalized_rate_type = _normalize_rate_type(rate_type)
        premium_dec = None
        if normalized_rate_type == RATE_TYPE_FLOATING:
            premium_dec = _to_decimal(rate_premium)
            if premium_dec is None:
                premium_dec = Decimal("0")
            if (
                premium_dec < RATE_PREMIUM_MIN_PERCENT
                or premium_dec > RATE_PREMIUM_MAX_PERCENT
            ):
                return False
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
        if count_dec * rate_dec < limit_min_dec:
            # The whole ad could never satisfy even one minimum order.
            logger.warning(
                "add_advertisement rejected: volume %s * rate %s below "
                "min limit %s for user %s",
                count_dec,
                rate_dec,
                limit_min_dec,
                id_user,
            )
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
                        crypto_rates=rate_dec,
                        count=count_dec,
                        payment_method=json.dumps(payment_ids),
                        amount_time=amount_time,
                        date=date,
                        advertisement=advertisement,
                        status=status,
                        id_user=id_user,
                        type_add=type_add,
                        limit_deals_min=limit_min_dec,
                        limit_deals_max=limit_max_dec,
                        terms=terms_text,
                        rate_type=normalized_rate_type,
                        rate_premium=premium_dec,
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
                rates_rows = await session.execute(
                    select(
                        Models.CryptocurrencyRates.crypto,
                        Models.CryptocurrencyRates.price,
                    )
                )
                rates_map = {symbol: price for symbol, price in rates_rows.all()}
                matched = [
                    offer
                    for offer in offers
                    if _offer_has_sellable_volume(offer, rates_map)
                    and user_payment_ids.intersection(
                        parse_payment_ids(offer.payment_method)
                    )
                ]
                if matched:
                    return matched
            finally:
                await session.aclose()

    async def select_payment_method_stats(
        crypto: str, currency: str, type_add: str
    ) -> dict:
        """{PaymentsAdmin id: (best_rate_or_None, offer_count)} for one market slice.

        "Best" is the lowest rate for sell ads (buyers look for the
        cheapest) and the highest for buy ads. Matching follows the
        same catalogue-to-record bridge as
        ``select_advertisement_user_method``; dead remainders whose
        remaining volume cannot satisfy their own minimum limit are
        excluded, exactly as in the offers list.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                admins = (
                    (await session.execute(select(Models.PaymentsAdmin)))
                    .scalars()
                    .all()
                )
                records = (
                    await session.execute(
                        select(Models.Payments.id, Models.Payments.payment_method)
                    )
                ).all()
                by_method: dict[str, set] = {}
                for record_id, method in records:
                    by_method.setdefault(str(method), set()).add(record_id)

                offers = (
                    (
                        await session.execute(
                            select(Models.Advertisement).where(
                                Models.Advertisement.crypto == crypto,
                                Models.Advertisement.currency == currency,
                                Models.Advertisement.type_add == type_add,
                                Models.Advertisement.advertisement.is_(True),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                rates_rows = await session.execute(
                    select(
                        Models.CryptocurrencyRates.crypto,
                        Models.CryptocurrencyRates.price,
                    )
                )
                rates_map = {symbol: price for symbol, price in rates_rows.all()}
                offers = [o for o in offers if _offer_has_sellable_volume(o, rates_map)]

                stats = {}
                for admin in admins:
                    candidates = {str(admin.id)}
                    if admin.name:
                        candidates.add(admin.name)
                        candidates.update(
                            part for part in admin.name.split("_") if part
                        )
                    record_ids = set()
                    for candidate in candidates:
                        record_ids.update(by_method.get(candidate, set()))
                    matched = [
                        o
                        for o in offers
                        if record_ids.intersection(parse_payment_ids(o.payment_method))
                    ]
                    if not matched:
                        continue
                    rates = [
                        r
                        for r in (_effective_offer_rate(o, rates_map) for o in matched)
                        if r is not None and r > 0
                    ]
                    if not rates:
                        continue
                    best = min(rates) if type_add == "sell" else max(rates)
                    stats[admin.id] = (best, len(matched))
                return stats
            finally:
                await session.aclose()

    async def select_market_average_rate(crypto: str, currency: str):
        """Mean rate across published ads for one crypto/fiat pair.

        Used for the price-deviation warning before a deal is created;
        returns a Decimal or None when no priced ads exist.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                rows = (
                    (
                        await session.execute(
                            select(Models.Advertisement).where(
                                Models.Advertisement.crypto == crypto,
                                Models.Advertisement.currency == currency,
                                Models.Advertisement.advertisement.is_(True),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                rates_rows = await session.execute(
                    select(
                        Models.CryptocurrencyRates.crypto,
                        Models.CryptocurrencyRates.price,
                    )
                )
                rates_map = {symbol: price for symbol, price in rates_rows.all()}
                rates = [
                    r
                    for r in (_effective_offer_rate(o, rates_map) for o in rows)
                    if r is not None and r > 0
                ]
                if not rates:
                    return None
                return sum(rates) / len(rates)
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
        cryptocurrency: str,
    ) -> int | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(func.count())
                    .select_from(Models.Advertisement)
                    .where(Models.Advertisement.crypto == cryptocurrency)
                )
                count = result.scalar_one()
                return count or None
            finally:
                await session.aclose()

    async def select_crypto_ad_counts(
        currency: str | None = None,
        type_add: str | None = None,
        exclude_user_id: int | None = None,
    ) -> dict:
        """{crypto: published advertisement count} for the market badges, one GROUP BY query.

        The optional filters let a badge count only the ads the current
        user can actually open from that market screen: a specific fiat
        ``currency`` (the user's chosen market currency), a specific ad
        ``type_add``, and optionally excluding the user's own ads (the
        offers list hides them). Dust remainders whose remaining volume
        cannot satisfy their own minimum limit are excluded too — same
        condition as the offers list — otherwise the badge advertises
        ads that disappear at the payment-method step. With no filters
        all published ads count.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            stmt = (
                select(Models.Advertisement.crypto, func.count())
                .where(Models.Advertisement.advertisement.is_(True))
                .where(
                    or_(
                        Models.Advertisement.count.is_(None),
                        Models.Advertisement.crypto_rates.is_(None),
                        Models.Advertisement.limit_deals_min.is_(None),
                        Models.Advertisement.limit_deals_min <= 0,
                        Models.Advertisement.count * Models.Advertisement.crypto_rates
                        >= Models.Advertisement.limit_deals_min,
                    )
                )
                .group_by(Models.Advertisement.crypto)
            )
            if currency is not None:
                stmt = stmt.where(Models.Advertisement.currency == currency)
            if type_add is not None:
                stmt = stmt.where(Models.Advertisement.type_add == type_add)
            if exclude_user_id is not None:
                stmt = stmt.where(Models.Advertisement.id_user != exclude_user_id)
            result = await session.execute(stmt)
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
                    rate_type = _normalize_rate_type(
                        getattr(advertisement, "rate_type", None)
                    )
                    effective_rate = advertisement.crypto_rates
                    if rate_type == RATE_TYPE_FLOATING:
                        if (
                            str(advertisement.crypto or "").upper() == "USDT"
                            and str(advertisement.currency or "").upper() == "USD"
                        ):
                            market_rate = Decimal("1")
                        else:
                            rate_result = await session.execute(
                                select(Models.CryptocurrencyRates.price).where(
                                    Models.CryptocurrencyRates.crypto
                                    == _market_rate_key(
                                        advertisement.crypto,
                                        advertisement.currency,
                                    )
                                )
                            )
                            market_rate = rate_result.scalar_one_or_none()
                        effective_rate = _effective_offer_rate(
                            advertisement, market_rate=market_rate
                        )
                    return OfferInfo(
                        advertisement.id,
                        advertisement.crypto,
                        advertisement.currency,
                        effective_rate,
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
                        getattr(advertisement, "terms", None),
                        rate_type,
                        (
                            getattr(advertisement, "rate_premium", None)
                            if rate_type == RATE_TYPE_FLOATING
                            else None
                        ),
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
                    .values(advertisement=status_offer, status=status_offer)
                )
                await session.commit()
            finally:
                await session.aclose()

    async def resume_user_trades(id_user: int) -> int:
        """Reactivate every paused offer owned by ``id_user``.

        Offers taken off publication (``advertisement`` false) are
        published again and the legacy trading flag (``status``) is
        switched back on, so the market menu's active/total counter
        matches what the listings show. Returns how many offers were
        changed. No balance moves: sell-offer escrow was already
        debited at creation and stays reserved while an offer is off.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Advertisement)
                    .where(
                        Models.Advertisement.id_user == id_user,
                        or_(
                            Models.Advertisement.advertisement.is_not(True),
                            Models.Advertisement.status.is_not(True),
                        ),
                    )
                    .values(advertisement=True, status=True)
                )
                await session.commit()
                return result.rowcount or 0
            finally:
                await session.aclose()

    async def update_crypto_rates_offer(
        id_user: int,
        id_offer: int,
        new_crypto_rate,
        rate_type: str | None = None,
        rate_premium=None,
    ) -> bool:
        """Update the offer rate/mode; False on invalid input or foreign offer.

        Without an explicit ``rate_type`` the offer is stored as a fixed
        rate (the historical behaviour of this method).
        """
        rate_dec = _to_decimal(new_crypto_rate)
        if rate_dec is None or rate_dec <= 0:
            return False
        normalized_rate_type = _normalize_rate_type(rate_type)
        premium_dec = None
        if normalized_rate_type == RATE_TYPE_FLOATING:
            premium_dec = _to_decimal(rate_premium)
            if premium_dec is None:
                premium_dec = Decimal("0")
            if (
                premium_dec < RATE_PREMIUM_MIN_PERCENT
                or premium_dec > RATE_PREMIUM_MAX_PERCENT
            ):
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
                        crypto_rates=rate_dec,
                        rate_type=normalized_rate_type,
                        rate_premium=premium_dec,
                    )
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
                    .values(limit_deals_min=min_dec, limit_deals_max=max_dec)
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
