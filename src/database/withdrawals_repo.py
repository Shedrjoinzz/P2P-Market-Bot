"""Withdrawals: atomic debit, broadcast marking, exactly-once refund.

Creation debits ``amount + fee`` from the user's balance in the same
transaction as the withdrawal row (conditional debit -- insufficient
funds create nothing). Failure refunds exactly once: the status flip
``processing|broadcast -> failed`` is conditional on the current
status under the row lock, so a second failure attempt is a no-op.
"""

import logging
from datetime import date
from decimal import Decimal

from sqlalchemy import func, insert, select, update

from ._common import (
    _credit_balance,
    _debit_balance_conditional,
    _record_ledger,
    _to_decimal,
)
from .dbsession import create_session_pool
from .model import Models, WithdrawalFeeStatInfo, WithdrawalInfo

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
        row.network_fee,
        row.network_fee_coin,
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
    async def sum_pending_withdrawals_by_coin() -> dict:
        """{coin: sum(amount) for processing/broadcast withdrawals}.

        Those amounts were already debited from user balances at
        creation, so the hot-wallet accounting adds them back as
        obligations: the coins still have to leave the hot wallet.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(
                        Models.Withdrawals.coin,
                        func.coalesce(func.sum(Models.Withdrawals.amount), 0),
                    )
                    .where(Models.Withdrawals.status.in_(["processing", "broadcast"]))
                    .group_by(Models.Withdrawals.coin)
                )
                return {
                    str(coin).upper(): Decimal(str(total or 0))
                    for coin, total in result.all()
                }
            finally:
                await session.aclose()

    @staticmethod
    async def record_withdrawal_txid(withdrawal_id: int, txid: str) -> bool:
        """Persist the prepared txid while still ``processing``.

        The worker records the (locally computed) txid *before* the
        signed transaction is sent, so a crash between send and the
        ``broadcast`` mark can never cause a re-send (double payout):
        the next cycle finds the txid on the row and only tracks its
        confirmation. Conditional on status + empty txid, so a second
        recorder loses cleanly.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Withdrawals)
                    .where(
                        Models.Withdrawals.id == withdrawal_id,
                        Models.Withdrawals.status == "processing",
                        Models.Withdrawals.txid.is_(None),
                    )
                    .values(txid=txid)
                )
                if flipped.rowcount != 1:
                    return False
                await session.commit()
                return True
            finally:
                await session.aclose()

    @staticmethod
    async def clear_withdrawal_txid(withdrawal_id: int) -> bool:
        """Forget a pre-send txid whose broadcast was definitively rejected.

        Only while still ``processing``. The worker calls this when
        the chain API answered HTTP 4xx (the signed payload was not
        accepted for broadcast) or, for TON, when the wallet is
        provably still undeployed — in both cases the recorded txid
        was never sent, and leaving it would strand the withdrawal
        in confirmation tracking. Clearing lets the next cycle
        re-broadcast; the double-payout guard is untouched because
        the message demonstrably never executed.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Withdrawals)
                    .where(
                        Models.Withdrawals.id == withdrawal_id,
                        Models.Withdrawals.status == "processing",
                    )
                    .values(txid=None)
                )
                if flipped.rowcount != 1:
                    return False
                await session.commit()
                return True
            finally:
                await session.aclose()

    @staticmethod
    async def sum_withdrawals_today(id_user: int, coin: str):
        """Sum of withdrawal amounts created today (fees excluded).

        Counts every non-failed attempt (processing/broadcast/
        completed) so a daily cap cannot be dodged by re-trying
        failed broadcasts the same day.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(func.coalesce(func.sum(Models.Withdrawals.amount), 0)).where(
                        Models.Withdrawals.id_user == id_user,
                        Models.Withdrawals.coin == coin,
                        Models.Withdrawals.date == date.today(),
                        Models.Withdrawals.status.in_(
                            ["processing", "broadcast", "completed"]
                        ),
                    )
                )
                return _to_decimal(result.scalar_one()) or Decimal("0")
            finally:
                await session.aclose()

    @staticmethod
    async def set_withdrawal_network_fee(
        withdrawal_id: int, amount, fee_coin: str
    ) -> bool:
        """Record the actual chain fee paid for this payout.

        Overwrites any earlier estimate (ETH broadcast estimate vs
        receipt-refined value; Tron value arrives from tx info
        after mining). Monitoring only -- never touches the amount
        debited from the user.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Withdrawals)
                    .where(Models.Withdrawals.id == withdrawal_id)
                    .values(
                        network_fee=_to_decimal(amount),
                        network_fee_coin=fee_coin,
                    )
                )
                if flipped.rowcount != 1:
                    return False
                await session.commit()
                return True
            finally:
                await session.aclose()

    @staticmethod
    async def select_withdrawal_fee_stats() -> list:
        """Measured-cost aggregates grouped by route, fee asset, status.

        Only rows with a recorded network fee and a post-broadcast
        status count (processing rows may still be estimates from a
        send that never landed). The admin view turns these into
        per-route averages and break-even flat fees.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(
                        Models.Withdrawals.coin,
                        Models.Withdrawals.network,
                        Models.Withdrawals.network_fee_coin,
                        Models.Withdrawals.status,
                        func.count(Models.Withdrawals.id),
                        func.coalesce(func.sum(Models.Withdrawals.amount), 0),
                        func.coalesce(func.sum(Models.Withdrawals.fee), 0),
                        func.coalesce(func.sum(Models.Withdrawals.network_fee), 0),
                    )
                    .where(
                        Models.Withdrawals.network_fee.is_not(None),
                        Models.Withdrawals.status.in_(
                            ["broadcast", "completed", "failed"]
                        ),
                    )
                    .group_by(
                        Models.Withdrawals.coin,
                        Models.Withdrawals.network,
                        Models.Withdrawals.network_fee_coin,
                        Models.Withdrawals.status,
                    )
                )
                return [
                    WithdrawalFeeStatInfo(
                        coin=row[0],
                        network=row[1],
                        fee_coin=row[2],
                        status=row[3],
                        count=int(row[4]),
                        amount_sum=_to_decimal(row[5]) or Decimal("0"),
                        charged_sum=_to_decimal(row[6]) or Decimal("0"),
                        network_sum=_to_decimal(row[7]) or Decimal("0"),
                    )
                    for row in result.all()
                ]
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
