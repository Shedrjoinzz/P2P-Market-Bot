"""Shared DB-layer plumbing: order-state constants and the money
helpers (Decimal conversion, balance moves, ledger writes, offer
reservation undo) used by the *_repo modules. Private to the
database package; DExecute in dbase.py is the public facade.
"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal, InvalidOperation, localcontext

from sqlalchemy import insert, select, update

from .dbsession import create_session_pool
from .model import Models, OrderInfo

logger = logging.getLogger(__name__)

ORDER_AWAITING_SELLER = "awaiting_seller"
ORDER_CREATED = "created"
ORDER_PAID = "paid"
ORDER_RECEIPT_CONFIRMED = "receipt_confirmed"
ORDER_COMPLETED = "completed"
ORDER_CANCELLED = "cancelled"
ORDER_EXPIRED = "expired"
ORDER_DISPUTED = "disputed"
ORDER_ACTIVE_STATUSES = (
    ORDER_AWAITING_SELLER,
    ORDER_CREATED,
    ORDER_PAID,
    ORDER_RECEIPT_CONFIRMED,
    ORDER_DISPUTED,
)


def _acceptor_id(order) -> int | None:
    """Party that must accept or reject a newly created deal.

    The acceptor is always the offer owner: the seller for sell
    offers, the buyer for buy offers (the initiating actor is the
    counterparty in both cases).
    """
    if getattr(order, "type_order", None) == "buy":
        return order.buyer_id
    return order.seller_id


def _to_decimal(value) -> Decimal | None:
    """Convert user/DB numeric input to a finite Decimal, or None if invalid."""
    if isinstance(value, bool):
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return dec if dec.is_finite() else None


RATE_TYPE_FIXED = "fixed"
RATE_TYPE_FLOATING = "floating"
RATE_PREMIUM_MIN_PERCENT = Decimal("-50")
RATE_PREMIUM_MAX_PERCENT = Decimal("50")


def _normalize_rate_type(value) -> str:
    """Return the canonical rate mode; legacy/unknown values are fixed."""
    if isinstance(value, str) and value.strip().lower() == RATE_TYPE_FLOATING:
        return RATE_TYPE_FLOATING
    return RATE_TYPE_FIXED


def _market_rate_key(crypto, currency) -> str:
    """CryptocurrencyRates symbol for one coin priced in a fiat currency."""
    coin = str(crypto or "").strip().upper()
    quote = str(currency or "").strip().upper()
    if quote == "USD":
        quote = "USDT"
    return f"{coin}{quote}"


def _floating_factor(premium) -> Decimal:
    premium_dec = _to_decimal(premium) or Decimal("0")
    return Decimal("1") + premium_dec / Decimal("100")


def _effective_offer_rate(offer, rates_map=None, market_rate=None):
    """Current fiat price of one coin under an offer.

    Fixed offers return the stored ``crypto_rates``. Floating offers are
    repriced from the latest stored exchange rate plus the owner's
    percentage adjustment; when no usable exchange rate is available the
    last stored effective snapshot is kept as a safe fallback.
    """
    stored = _to_decimal(getattr(offer, "crypto_rates", None))
    if _normalize_rate_type(getattr(offer, "rate_type", None)) != RATE_TYPE_FLOATING:
        return stored
    base = _to_decimal(market_rate) if market_rate is not None else None
    if base is None and rates_map is not None:
        crypto = getattr(offer, "crypto", None)
        currency = getattr(offer, "currency", None)
        if crypto and currency:
            if (
                str(crypto).strip().upper() == "USDT"
                and str(currency).strip().upper() == "USD"
            ):
                base = Decimal("1")
            else:
                try:
                    raw = rates_map.get(_market_rate_key(crypto, currency))
                except AttributeError:
                    raw = None
                base = _to_decimal(raw)
    if base is None or base <= 0:
        return stored
    factor = _floating_factor(getattr(offer, "rate_premium", None))
    if factor <= 0:
        return stored
    with localcontext() as ctx:
        ctx.prec = 50
        return (base * factor).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)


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
