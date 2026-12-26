"""Withdrawals: atomic debit, broadcast marking, exactly-once refund.

Creation debits ``amount + fee`` from the user's balance in the same
transaction as the withdrawal row (conditional debit -- insufficient
funds create nothing). Failure refunds exactly once: the status flip
``processing|broadcast -> failed`` is conditional on the current
status under the row lock, so a second failure attempt is a no-op.
"""

import logging
from datetime import date

from sqlalchemy import insert, select, update

from ._common import _credit_balance, _debit_balance_conditional, _record_ledger
from .dbsession import create_session_pool
from .model import Models, WithdrawalInfo

logger = logging.getLogger(__name__)


def _withdrawal_info(row) -> WithdrawalInfo:
    # Snapshot fields: ORM attributes expire on later flushes.
    return WithdrawalInfo(
        row.id,
        row.id_user,
        row.coin,
        row.network,
        row.address,
        row.amount,
        row.fee,
        row.txid,
        row.status,
        row.date,
    )


class WithdrawalsRepo:
    @staticmethod
    async def create_withdrawal(
        id_user: int, coin: str, network: str, address: str, amount, fee
    ) -> int | None:
        """Debit amount+fee and open a processing withdrawal. None if broke."""
        total = amount + fee
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                debited = await _debit_balance_conditional(
                    session, id_user, coin, total
                )
                if not debited:
                    return None
                await _record_ledger(session, id_user, coin, -total, "withdrawal")
                inserted = await session.execute(
                    insert(Models.Withdrawals)
                    .values(
                        id_user=id_user,
                        coin=coin,
                        network=network,
                        address=address,
                        amount=amount,
                        fee=fee,
                        txid=None,
                        status="processing",
                        date=date.today(),
                    )
                    .returning(Models.Withdrawals.id)
                )
                new_id = inserted.scalar_one()
                await session.commit()
                return new_id
            finally:
                await session.aclose()

    @staticmethod
    async def select_pending_withdrawals() -> list:
        """processing + broadcast withdrawals, oldest first."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Withdrawals)
                    .where(Models.Withdrawals.status.in_(["processing", "broadcast"]))
                    .order_by(Models.Withdrawals.id)
                )
                return [_withdrawal_info(row) for row in result.scalars().all()]
            finally:
                await session.aclose()

    @staticmethod
    async def mark_withdrawal_broadcast(withdrawal_id: int, txid: str) -> bool:
        """processing -> broadcast with the chain txid. False if not pending."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Withdrawals)
                    .where(
                        Models.Withdrawals.id == withdrawal_id,
                        Models.Withdrawals.status == "processing",
                    )
                    .values(status="broadcast", txid=txid)
                )
                if flipped.rowcount != 1:
                    return False
                await session.commit()
                return True
            finally:
                await session.aclose()

    @staticmethod
    async def complete_withdrawal(withdrawal_id: int) -> bool:
        """broadcast -> completed. False if not in broadcast state."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Withdrawals)
                    .where(
                        Models.Withdrawals.id == withdrawal_id,
                        Models.Withdrawals.status == "broadcast",
                    )
                    .values(status="completed")
                )
                if flipped.rowcount != 1:
                    return False
                await session.commit()
                return True
            finally:
                await session.aclose()

    @staticmethod
    async def fail_withdrawal(withdrawal_id: int) -> WithdrawalInfo | None:
        """Refund a processing/broadcast withdrawal exactly once.

        Returns the withdrawal info for user notification, or None
        when the row is missing or already in a terminal state
        (completed/failed) -- the refund then provably happened
        zero or one times, never twice.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Withdrawals)
                    .where(Models.Withdrawals.id == withdrawal_id)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None or row.status not in ("processing", "broadcast"):
                    return None
                info = _withdrawal_info(row)
                total = info.amount + info.fee
                await _credit_balance(session, info.id_user, info.coin, total)
                await _record_ledger(
                    session, info.id_user, info.coin, total, "withdrawal_refund"
                )
                flipped = await session.execute(
                    update(Models.Withdrawals)
                    .where(
                        Models.Withdrawals.id == withdrawal_id,
                        Models.Withdrawals.status.in_(["processing", "broadcast"]),
                    )
                    .values(status="failed")
                )
                if flipped.rowcount != 1:
                    await session.rollback()
                    return None
                await session.commit()
                return info
            finally:
                await session.aclose()
