"""Sweeps: consolidation of deposit-address balances into the main wallet.

One row per sweep attempt. At most one in-flight (processing or
broadcast) sweep per (from_address, network): creation returns None
while another sweep for the same source is pending, so hourly cycles
never double-spend an address. Failure is terminal for the row only —
the funds stay put and the next discovery cycle may retry.
"""

import logging
from datetime import date

from sqlalchemy import insert, select, update

from .dbsession import create_session_pool
from .model import Models, SweepInfo

logger = logging.getLogger(__name__)


def _sweep_info(row) -> SweepInfo:
    # Snapshot fields: ORM attributes expire on later flushes.
    return SweepInfo(
        row.id,
        row.coin,
        row.network,
        row.from_address,
        row.from_index,
        row.id_user,
        row.to_address,
        row.amount,
        row.txid,
        row.status,
        row.date,
    )


class SweepsRepo:
    @staticmethod
    async def create_sweep(
        coin: str,
        network: str,
        from_address: str,
        from_index: int,
        id_user: int,
        to_address: str,
        amount,
    ) -> int | None:
        """Open a processing sweep. None while one is already in flight."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                existing = await session.execute(
                    select(Models.Sweeps.id).where(
                        Models.Sweeps.from_address == from_address,
                        Models.Sweeps.network == network,
                        Models.Sweeps.status.in_(["processing", "broadcast"]),
                    )
                )
                if existing.first() is not None:
                    return None
                inserted = await session.execute(
                    insert(Models.Sweeps)
                    .values(
                        coin=coin,
                        network=network,
                        from_address=from_address,
                        from_index=from_index,
                        id_user=id_user,
                        to_address=to_address,
                        amount=amount,
                        txid=None,
                        status="processing",
                        date=date.today(),
                    )
                    .returning(Models.Sweeps.id)
                )
                new_id = inserted.scalar_one()
                await session.commit()
                return new_id
            finally:
                await session.aclose()

    @staticmethod
    async def select_pending_sweeps() -> list:
        """processing + broadcast sweeps, oldest first."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Sweeps)
                    .where(Models.Sweeps.status.in_(["processing", "broadcast"]))
                    .order_by(Models.Sweeps.id)
                )
                return [_sweep_info(row) for row in result.scalars().all()]
            finally:
                await session.aclose()

    @staticmethod
    async def mark_sweep_broadcast(sweep_id: int, txid: str) -> bool:
        """processing -> broadcast with the chain txid. False if not pending."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Sweeps)
                    .where(
                        Models.Sweeps.id == sweep_id,
                        Models.Sweeps.status == "processing",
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
    async def complete_sweep(sweep_id: int) -> bool:
        """broadcast -> completed. False if not in broadcast state."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Sweeps)
                    .where(
                        Models.Sweeps.id == sweep_id,
                        Models.Sweeps.status == "broadcast",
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
    async def fail_sweep(sweep_id: int) -> bool:
        """processing|broadcast -> failed. False in terminal states.

        No refund concept here: funds never left the source address
        (or the broadcast tx reverted), so nothing to undo.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                flipped = await session.execute(
                    update(Models.Sweeps)
                    .where(
                        Models.Sweeps.id == sweep_id,
                        Models.Sweeps.status.in_(["processing", "broadcast"]),
                    )
                    .values(status="failed")
                )
                if flipped.rowcount != 1:
                    return False
                await session.commit()
                return True
            finally:
                await session.aclose()
