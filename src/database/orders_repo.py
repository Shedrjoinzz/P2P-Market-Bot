"""Orders (deals): creation, state machine, expiry, disputes."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import and_, bindparam, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from src.settings.config import DEAL_ACCEPT_TIMEOUT_MINUTES
from src.system import check_crypto

from ._common import (
    ORDER_ACTIVE_STATUSES,
    ORDER_AWAITING_SELLER,
    ORDER_CANCELLED,
    ORDER_COMPLETED,
    ORDER_CREATED,
    ORDER_DISPUTED,
    ORDER_EXPIRED,
    ORDER_PAID,
    ORDER_RECEIPT_CONFIRMED,
    _acceptor_id,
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


class OrdersRepo:
    """See module docstring; methods are plain functions on the class (called via the DExecute facade)."""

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

                blacklist_res = await session.execute(
                    select(Models.UserBlacklist.id).where(
                        or_(
                            and_(
                                Models.UserBlacklist.blocker_id == buyer_id,
                                Models.UserBlacklist.blocked_id == seller_id,
                            ),
                            and_(
                                Models.UserBlacklist.blocker_id == seller_id,
                                Models.UserBlacklist.blocked_id == buyer_id,
                            ),
                        )
                    )
                )
                if blacklist_res.scalar_one_or_none() is not None:
                    logger.warning(
                        "create_order rejected: %s and %s are blacklisted",
                        buyer_id,
                        seller_id,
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

                market_rate = None
                if (
                    _normalize_rate_type(getattr(offer, "rate_type", None))
                    == "floating"
                ):
                    if (
                        str(offer.crypto or "").upper() == "USDT"
                        and str(offer.currency or "").upper() == "USD"
                    ):
                        market_rate = Decimal("1")
                    else:
                        market_res = await session.execute(
                            select(Models.CryptocurrencyRates.price).where(
                                Models.CryptocurrencyRates.crypto
                                == _market_rate_key(offer.crypto, offer.currency)
                            )
                        )
                        market_rate = market_res.scalar_one_or_none()
                rate_dec = _effective_offer_rate(
                    offer, market_rate=market_rate
                ) or Decimal("0")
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
                        status=ORDER_AWAITING_SELLER,
                        idempotency_key=idempotency_key,
                        type_order=offer.type_add,
                        crypto=offer.crypto,
                        currency=offer.currency,
                        payment_method=str(payment_id_int),
                        payment_id=payment_id_int,
                        crypto_rate=rate_dec,
                        count=amount_dec,
                        amount_fiat=amount_dec * rate_dec,
                        time_deals=minutes,
                        # Acceptance deadline first; the payment timer
                        # (``minutes``) starts only when the offer owner
                        # accepts the deal (see transition_order).
                        expires_at=datetime.now(timezone.utc)
                        + timedelta(minutes=DEAL_ACCEPT_TIMEOUT_MINUTES),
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

        accept: offer owner (seller for sell offers, buyer for buy
        offers), awaiting_seller -> created; starts the payment timer.
        reject: offer owner, awaiting_seller -> cancelled (reservation
        undone).
        confirm_payment: buyer, created -> paid (fiat sent).
        confirm_receipt: seller, paid -> receipt_confirmed (seller fixes
        the fact of fiat receipt; no coins move yet).
        send_coins: seller, receipt_confirmed -> completed (escrow
        released to buyer).
        cancel: buyer (fiat payer), awaiting_seller/created -> cancelled
        (reservation undone); the seller may cancel only while awaiting
        acceptance. Once accepted, the fiat receiver must NOT be able
        to cancel: the payer may already have sent fiat off-bot before
        pressing "I paid", and cancelling would refund the reservation
        while the seller keeps the money. If the payer never pays, the
        expiry sweep cancels instead; after payment, disputes apply.
        dispute: buyer or seller, paid -> disputed (escrow frozen; manual
        resolution happens outside the bot).
        """
        transitions = {
            "accept": (ORDER_AWAITING_SELLER, ORDER_CREATED, "acceptor"),
            "reject": (ORDER_AWAITING_SELLER, ORDER_CANCELLED, "acceptor"),
            "confirm_payment": (ORDER_CREATED, ORDER_PAID, "buyer"),
            "confirm_receipt": (ORDER_PAID, ORDER_RECEIPT_CONFIRMED, "seller"),
            "send_coins": (ORDER_RECEIPT_CONFIRMED, ORDER_COMPLETED, "seller"),
            "cancel": (
                (ORDER_AWAITING_SELLER, ORDER_CREATED),
                ORDER_CANCELLED,
                "any",
            ),
            "dispute": (
                (ORDER_PAID, ORDER_RECEIPT_CONFIRMED),
                ORDER_DISPUTED,
                "any",
            ),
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
            if role == "acceptor" and actor_id != _acceptor_id(order):
                logger.warning(
                    "transition_order denied: user %s is not the offer owner "
                    "of order %s",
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
            allowed_from = (
                from_status if isinstance(from_status, tuple) else (from_status,)
            )
            if order.status not in allowed_from:
                logger.warning(
                    "transition_order denied: order %s is %s, action %s needs %s",
                    order_id,
                    order.status,
                    action,
                    from_status,
                )
                return False
            if (
                action == "cancel"
                and order.status == ORDER_CREATED
                and actor_id == order.seller_id
            ):
                logger.warning(
                    "transition_order denied: seller %s (fiat receiver) cannot "
                    "cancel accepted order %s; only the buyer may cancel, "
                    "or the deal expires/is disputed",
                    actor_id,
                    order_id,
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
                    Models.Orders.status == order.status,
                )
                .values(status=to_status)
            )
            if updated.rowcount != 1:
                return False

            if action == "accept":
                # Start the payment timer only now that the offer
                # owner has accepted the deal.
                pay_minutes = (
                    order.time_deals
                    if isinstance(order.time_deals, int) and order.time_deals > 0
                    else 15
                )
                await session.execute(
                    update(Models.Orders)
                    .where(Models.Orders.id == order_id)
                    .values(
                        expires_at=datetime.now(timezone.utc)
                        + timedelta(minutes=pay_minutes)
                    )
                )
            elif action == "send_coins":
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
            elif action in ("cancel", "reject"):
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

    async def create_order_review(
        order_id: int, from_user_id: int, rating, is_anonymous=False
    ) -> bool:
        """Record one party's thumbs-up/down review of a completed deal.

        Rating is 1 (positive) or -1 (negative). The counterparty's
        ``positive_reviews``/``negative_reviews`` counter is incremented
        in the same transaction; the (order, reviewer) pair is unique,
        so a second review from the same party is rejected.
        """
        if isinstance(rating, bool):
            return False
        try:
            rating_int = int(rating)
        except (TypeError, ValueError):
            return False
        if (
            rating_int not in (1, -1)
            or rating_int != rating
            and not isinstance(rating, int)
        ):
            # Reject non-integer ratings such as 1.5 that int() truncated.
            if rating_int not in (1, -1):
                return False
            try:
                if Decimal(str(rating)) != rating_int:
                    return False
            except Exception:
                return False

        pool = await create_session_pool()
        try:
            async with pool.begin() as session:
                res = await session.execute(
                    select(Models.Orders)
                    .where(Models.Orders.id == order_id)
                    .with_for_update()
                )
                order = res.scalar_one_or_none()
                if order is None or order.status != ORDER_COMPLETED:
                    return False
                if from_user_id == order.buyer_id:
                    to_user_id = order.seller_id
                elif from_user_id == order.seller_id:
                    to_user_id = order.buyer_id
                else:
                    return False

                existing = await session.execute(
                    select(Models.OrderReviews.id).where(
                        Models.OrderReviews.order_id == order_id,
                        Models.OrderReviews.from_user_id == from_user_id,
                    )
                )
                if existing.first() is not None:
                    return False

                await session.execute(
                    insert(Models.OrderReviews).values(
                        order_id=order_id,
                        from_user_id=from_user_id,
                        to_user_id=to_user_id,
                        rating=rating_int,
                        is_anonymous=bool(is_anonymous),
                    )
                )
                counter_name = (
                    "positive_reviews" if rating_int == 1 else "negative_reviews"
                )
                counter = getattr(Models.Users, counter_name)
                await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == to_user_id)
                    .values({counter_name: func.coalesce(counter, 0) + 1})
                )
                return True
        except IntegrityError:
            logger.warning(
                "create_order_review duplicate for order %s user %s",
                order_id,
                from_user_id,
            )
            return False

    async def has_order_review(order_id: int, from_user_id: int) -> bool:
        """Whether this party already reviewed the given order."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            res = await session.execute(
                select(Models.OrderReviews.id).where(
                    Models.OrderReviews.order_id == order_id,
                    Models.OrderReviews.from_user_id == from_user_id,
                )
            )
            return res.first() is not None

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
                    Models.Orders.status.in_((ORDER_AWAITING_SELLER, ORDER_CREATED)),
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
                if order is None or order.status not in (
                    ORDER_AWAITING_SELLER,
                    ORDER_CREATED,
                ):
                    continue
                updated = await session.execute(
                    update(Models.Orders)
                    .where(
                        Models.Orders.id == order_id,
                        Models.Orders.status == order.status,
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
