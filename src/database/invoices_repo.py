"""Invoices: USD payment requests payable in any supported coin.

Creation is free (no debit — an invoice is a payment *request*, the
checks' prepaid sibling). Payment is an atomic internal transfer:
the payer is debited conditionally, the creator credited, a payment
row and both ledger entries written in one transaction. One-time
invoices flip ``active -> paid`` under the row lock so they can be
paid exactly once; multi-use invoices stay active. Creation and
payment both accept idempotency keys so double-taps cannot replay.
"""

import logging
import secrets
from datetime import datetime, timezone

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from ._common import (
    _credit_balance,
    _debit_balance_conditional,
    _record_ledger,
    _to_decimal,
)
from .dbsession import create_session_pool
from .model import InvoiceInfo, InvoicePaymentInfo, Models

logger = logging.getLogger(__name__)

INVOICE_ONCE = "once"
INVOICE_MULTI = "multi"
INVOICE_ACTIVE = "active"
INVOICE_PAID = "paid"
INVOICE_CANCELLED = "cancelled"


def _invoice_info(row) -> InvoiceInfo:
    return InvoiceInfo(
        row.id,
        row.code,
        row.id_user,
        row.invoice_type,
        row.amount_usd,
        row.status,
        row.comments_enabled,
        row.anonymous_allowed,
        row.hidden_message_enabled,
        row.hidden_message,
        row.created_at,
        row.paid_at,
    )


def _payment_info(row) -> InvoicePaymentInfo:
    return InvoicePaymentInfo(
        row.id,
        row.invoice_id,
        row.payer_id,
        row.coin,
        row.amount,
        row.amount_usd,
        row.comment,
        row.is_anonymous,
        row.created_at,
    )


async def _select_invoice_by_idempotency_key(key: str) -> InvoiceInfo | None:
    pool = await create_session_pool()
    async with pool.begin() as session:
        try:
            result = await session.execute(
                select(Models.Invoices).where(Models.Invoices.idempotency_key == key)
            )
            row = result.scalar_one_or_none()
            return _invoice_info(row) if row is not None else None
        finally:
            await session.aclose()


class InvoicesRepo:
    @staticmethod
    async def create_invoice(
        owner_id: int,
        invoice_type: str,
        amount_usd,
        idempotency_key: str | None = None,
    ) -> InvoiceInfo | None:
        """Open an active invoice. None on invalid type/amount.

        ``idempotency_key`` makes creation replay-safe: the same key
        returns the original invoice instead of creating a second.
        """
        amount_dec = _to_decimal(amount_usd)
        if amount_dec is None or amount_dec <= 0:
            return None
        if invoice_type not in (INVOICE_ONCE, INVOICE_MULTI):
            return None

        for _attempt in range(5):
            code = secrets.token_hex(18)
            pool = await create_session_pool()
            try:
                async with pool.begin() as session:
                    try:
                        if idempotency_key:
                            existing = await session.execute(
                                select(Models.Invoices).where(
                                    Models.Invoices.idempotency_key == idempotency_key
                                )
                            )
                            existing_row = existing.scalar_one_or_none()
                            if existing_row is not None:
                                return _invoice_info(existing_row)
                        inserted = await session.execute(
                            insert(Models.Invoices)
                            .values(
                                code=code,
                                idempotency_key=idempotency_key,
                                id_user=owner_id,
                                invoice_type=invoice_type,
                                amount_usd=amount_dec,
                                status=INVOICE_ACTIVE,
                                comments_enabled=True,
                                anonymous_allowed=True,
                                hidden_message_enabled=False,
                            )
                            .returning(Models.Invoices)
                        )
                        info = _invoice_info(inserted.scalar_one())
                        await session.commit()
                        return info
                    finally:
                        await session.aclose()
            except IntegrityError:
                if idempotency_key:
                    existing = await _select_invoice_by_idempotency_key(idempotency_key)
                    if existing is not None:
                        return existing
                continue
        return None

    @staticmethod
    async def select_invoice_by_code(code: str) -> InvoiceInfo | None:
        code = str(code or "").strip()
        if not code:
            return None
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Invoices).where(Models.Invoices.code == code)
                )
                row = result.scalar_one_or_none()
                return _invoice_info(row) if row is not None else None
            finally:
                await session.aclose()

    @staticmethod
    async def select_invoice(invoice_id: int) -> InvoiceInfo | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Invoices).where(Models.Invoices.id == invoice_id)
                )
                row = result.scalar_one_or_none()
                return _invoice_info(row) if row is not None else None
            finally:
                await session.aclose()

    @staticmethod
    async def select_user_invoices(owner_id: int) -> list:
        """The creator's invoices, newest first (all statuses)."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Invoices)
                    .where(Models.Invoices.id_user == owner_id)
                    .order_by(Models.Invoices.id.desc())
                )
                return [_invoice_info(row) for row in result.scalars().all()]
            finally:
                await session.aclose()

    @staticmethod
    async def set_invoice_permissions(
        invoice_id: int,
        owner_id: int,
        comments_enabled: bool | None = None,
        anonymous_allowed: bool | None = None,
    ) -> InvoiceInfo | None:
        """Update permission toggles; None if not owner/missing."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Invoices)
                    .where(Models.Invoices.id == invoice_id)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None or row.id_user != owner_id:
                    return None
                values = {}
                if comments_enabled is not None:
                    values["comments_enabled"] = bool(comments_enabled)
                if anonymous_allowed is not None:
                    values["anonymous_allowed"] = bool(anonymous_allowed)
                if values:
                    updated = await session.execute(
                        update(Models.Invoices)
                        .where(Models.Invoices.id == invoice_id)
                        .values(**values)
                        .returning(Models.Invoices)
                    )
                    info = _invoice_info(updated.scalar_one())
                    await session.commit()
                    return info
                return _invoice_info(row)
            finally:
                await session.aclose()

    @staticmethod
    async def set_invoice_hidden_message(
        invoice_id: int,
        owner_id: int,
        enabled: bool,
        message: str | None = None,
    ) -> InvoiceInfo | None:
        """Enable (optionally storing ``message``) or disable the hidden
        message revealed to a payer after a successful payment."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Invoices)
                    .where(Models.Invoices.id == invoice_id)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None or row.id_user != owner_id:
                    return None
                values = {"hidden_message_enabled": bool(enabled)}
                if message is not None:
                    values["hidden_message"] = message
                updated = await session.execute(
                    update(Models.Invoices)
                    .where(Models.Invoices.id == invoice_id)
                    .values(**values)
                    .returning(Models.Invoices)
                )
                info = _invoice_info(updated.scalar_one())
                await session.commit()
                return info
            finally:
                await session.aclose()

    @staticmethod
    async def delete_invoice(
        invoice_id: int, owner_id: int
    ) -> tuple[str, InvoiceInfo | None]:
        """Cancel an active invoice. (result, info): ok /
        already_paid / already_cancelled / forbidden / not_found."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Invoices)
                    .where(Models.Invoices.id == invoice_id)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None:
                    return "not_found", None
                info = _invoice_info(row)
                if info.id_user != owner_id:
                    return "forbidden", info
                if info.status == INVOICE_PAID:
                    return "already_paid", info
                if info.status == INVOICE_CANCELLED:
                    return "already_cancelled", info
                if info.status != INVOICE_ACTIVE:
                    return "not_found", info
                flipped = await session.execute(
                    update(Models.Invoices)
                    .where(
                        Models.Invoices.id == invoice_id,
                        Models.Invoices.status == INVOICE_ACTIVE,
                    )
                    .values(status=INVOICE_CANCELLED)
                )
                if flipped.rowcount != 1:
                    await session.rollback()
                    return "already_cancelled", info
                await session.commit()
                return "ok", info._replace(status=INVOICE_CANCELLED)
            finally:
                await session.aclose()

    @staticmethod
    async def pay_invoice(
        code: str,
        payer_id: int,
        coin: str,
        amount_coin,
        idempotency_key: str | None = None,
        comment: str | None = None,
        is_anonymous: bool = False,
    ) -> tuple[str, InvoiceInfo | None, InvoicePaymentInfo | None]:
        """Atomically transfer ``amount_coin`` of ``coin`` payer -> creator.

        Returns (result, invoice, payment): ``ok``, ``own``,
        ``already_paid``, ``cancelled``, ``not_found``,
        ``anonymous_not_allowed``, or ``insufficient``. A replayed
        ``idempotency_key`` returns the original payment untouched.
        Comments are dropped when the invoice forbids them.
        """
        code = str(code or "").strip()
        coin = str(coin or "").strip().upper()
        amount_dec = _to_decimal(amount_coin)
        if not code or not coin or amount_dec is None or amount_dec <= 0:
            return "not_found", None, None
        comment = (comment or "").strip() or None

        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                if idempotency_key:
                    existing = await session.execute(
                        select(Models.InvoicePayments).where(
                            Models.InvoicePayments.idempotency_key == idempotency_key
                        )
                    )
                    existing_row = existing.scalar_one_or_none()
                    if existing_row is not None:
                        payment = _payment_info(existing_row)
                        inv_result = await session.execute(
                            select(Models.Invoices).where(
                                Models.Invoices.id == payment.invoice_id
                            )
                        )
                        inv_row = inv_result.scalar_one_or_none()
                        return (
                            "ok",
                            _invoice_info(inv_row) if inv_row else None,
                            payment,
                        )

                result = await session.execute(
                    select(Models.Invoices)
                    .where(Models.Invoices.code == code)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None:
                    return "not_found", None, None
                info = _invoice_info(row)
                if info.id_user == payer_id:
                    return "own", info, None
                if info.status == INVOICE_PAID:
                    return "already_paid", info, None
                if info.status == INVOICE_CANCELLED:
                    return "cancelled", info, None
                if info.status != INVOICE_ACTIVE:
                    return "not_found", info, None
                if is_anonymous and not info.anonymous_allowed:
                    return "anonymous_not_allowed", info, None
                if not info.comments_enabled:
                    comment = None

                debited = await _debit_balance_conditional(
                    session, payer_id, coin, amount_dec
                )
                if not debited:
                    return "insufficient", info, None

                inserted = await session.execute(
                    insert(Models.InvoicePayments)
                    .values(
                        invoice_id=info.id,
                        payer_id=payer_id,
                        coin=coin,
                        amount=amount_dec,
                        amount_usd=info.amount_usd,
                        comment=comment,
                        is_anonymous=bool(is_anonymous),
                        idempotency_key=idempotency_key,
                    )
                    .returning(Models.InvoicePayments)
                )
                payment = _payment_info(inserted.scalar_one())

                await _credit_balance(session, info.id_user, coin, amount_dec)
                await _record_ledger(
                    session,
                    payer_id,
                    coin,
                    -amount_dec,
                    "invoice_payment",
                    idempotency_key=f"invoice_pay_debit:{payment.id}",
                )
                await _record_ledger(
                    session,
                    info.id_user,
                    coin,
                    amount_dec,
                    "invoice_receipt",
                    idempotency_key=f"invoice_pay_credit:{payment.id}",
                )

                paid_at = datetime.now(timezone.utc)
                if info.invoice_type == INVOICE_ONCE:
                    flipped = await session.execute(
                        update(Models.Invoices)
                        .where(
                            Models.Invoices.id == info.id,
                            Models.Invoices.status == INVOICE_ACTIVE,
                        )
                        .values(status=INVOICE_PAID, paid_at=paid_at)
                    )
                    if flipped.rowcount != 1:
                        await session.rollback()
                        return "already_paid", info, None
                    info = info._replace(status=INVOICE_PAID, paid_at=paid_at)

                await session.commit()
                return "ok", info, payment
            finally:
                await session.aclose()

    @staticmethod
    async def select_invoice_payments(invoice_id: int) -> list:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.InvoicePayments)
                    .where(Models.InvoicePayments.invoice_id == invoice_id)
                    .order_by(Models.InvoicePayments.id)
                )
                return [_payment_info(row) for row in result.scalars().all()]
            finally:
                await session.aclose()
