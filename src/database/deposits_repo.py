"""On-chain deposits: HD addresses + detected transfers + crediting.

Address derivation itself lives in ``src.system.wallet_hd`` (the DB
layer only allocates indices and stores rows). Crediting a detected
transfer happens in one transaction: row lock -> status must still
be ``pending`` -> balance credit + ledger row -> status ``credited``.
The (txid, network) unique constraint is the second line of defence
against double-crediting.
"""

import logging
from datetime import date

from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError

from src.system import wallet_hd

from ._common import _credit_balance, _record_ledger
from .dbsession import create_session_pool
from .model import DepositTxInfo, Models

logger = logging.getLogger(__name__)


class DepositsRepo:
    @staticmethod
    async def select_deposit_address(id_user: int, coin: str, network: str):
        """Existing deposit address for (user, coin, network), or None."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.DepositAddress.address).where(
                        Models.DepositAddress.id_user == id_user,
                        Models.DepositAddress.coin == coin,
                        Models.DepositAddress.network == network,
                    )
                )
                return result.scalar_one_or_none()
            finally:
                await session.aclose()

    @staticmethod
    async def select_deposit_address_on_chain(id_user: int, network: str):
        """(address, derivation_index) of ANY of the user's rows on a chain.

        Ethereum routes (ETH coin and USDT-on-ETH) share one address
        per user: indices are allocated per chain (network), so a
        second coin on the same chain reuses the existing address.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(
                        Models.DepositAddress.address,
                        Models.DepositAddress.derivation_index,
                    ).where(
                        Models.DepositAddress.id_user == id_user,
                        Models.DepositAddress.network == network,
                    )
                )
                row = result.first()
                return (row[0], row[1]) if row else None
            finally:
                await session.aclose()

    @staticmethod
    async def allocate_deposit_index(network: str) -> int:
        """Next free derivation index on a chain (network).

        Ethereum and BNB Smart Chain share one derivation
        (identical addresses), so they draw from a single index
        pool. Allocating BSC from its own empty pool re-derived
        index 0 -- an existing ETH address -- and every insert
        then collided on the address unique constraint, so BSC
        deposits dead-ended on "contact support". With the
        shared pool BSC gets its own row/address at a fresh
        index: the address column is globally unique, and the
        monitor/sweeps dispatch per (network, address) row, so
        a BSC row must exist for BSC transfers to be seen.

        Read-max-plus-one is racy under true concurrency; the insert
        path retries on the address unique constraint, and address
        creation is user-paced, so collisions self-heal.
        """
        networks = ("ETH", "BSC") if network in ("ETH", "BSC") else (network,)
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(func.max(Models.DepositAddress.derivation_index)).where(
                        Models.DepositAddress.network.in_(networks)
                    )
                )
                current_max = result.scalar_one()
                return 0 if current_max is None else int(current_max) + 1
            finally:
                await session.aclose()

    @staticmethod
    async def insert_deposit_address(
        id_user: int, coin: str, network: str, address: str, derivation_index: int
    ) -> bool:
        """Store a freshly derived address. False on unique collision."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.DepositAddress).values(
                        id_user=id_user,
                        coin=coin,
                        network=network,
                        address=address,
                        derivation_index=derivation_index,
                        date=date.today(),
                    )
                )
                # Explicit commit: returning inside pool.begin() would
                # hit the finally-aclose rollback before block exit.
                await session.commit()
                return True
            except IntegrityError:
                return False
            finally:
                await session.aclose()

    @staticmethod
    async def select_all_deposit_addresses() -> list:
        """All deposit addresses as (id_user, coin, network, address) tuples."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(
                        Models.DepositAddress.id_user,
                        Models.DepositAddress.coin,
                        Models.DepositAddress.network,
                        Models.DepositAddress.address,
                    )
                )
                return result.all()
            finally:
                await session.aclose()

    @staticmethod
    async def select_deposit_addresses_for_sweep() -> list:
        """All deposit addresses with derivation indices, for sweeps.

        Returns (id_user, coin, network, address, derivation_index)
        tuples; one row per allocated chain address.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(
                        Models.DepositAddress.id_user,
                        Models.DepositAddress.coin,
                        Models.DepositAddress.network,
                        Models.DepositAddress.address,
                        Models.DepositAddress.derivation_index,
                    )
                )
                return result.all()
            finally:
                await session.aclose()

    @staticmethod
    async def get_deposit_address(
        id_user: int, coin: str, network: str | None = None
    ) -> str | None:
        """Per-user HD deposit address for a (coin, network) route, or None.

        None when deposits are disabled, the route is unsupported, or
        (with multiple routes and no network given) the caller must
        first ask the user which network -- handlers use
        ``wallet_hd.enabled_deposit_networks`` for that. Indices are
        allocated per chain, so ETH and USDT-on-ETH share the user's
        Ethereum address. BSC shares the derivation but not the
        row: it draws indices from the same pool yet stores its
        own address (see ``allocate_deposit_index``) so the
        monitor can watch BSC transfers. Allocation + insert retry on the address
        unique constraint keeps concurrent first-deposits for two
        users from ever sharing an address.
        """
        wallet = wallet_hd.get_wallet()
        if wallet is None:
            return None
        routes = wallet_hd.deposit_networks(coin)
        if network is None:
            if len(routes) != 1:
                return None
            network = routes[0]
        if network not in routes:
            return None
        existing = await DepositsRepo.select_deposit_address(id_user, coin, network)
        if existing is not None:
            return existing
        on_chain = await DepositsRepo.select_deposit_address_on_chain(id_user, network)
        if on_chain is not None:
            # Same chain, other coin: the address is shared (ETH coin and
            # USDT-on-ETH receive on one address), so no second row --
            # the monitor routes by asset type, not by row coin.
            return on_chain[0]
        for _attempt in range(3):
            index = await DepositsRepo.allocate_deposit_index(network)
            address = wallet.address(coin, network, index)
            if await DepositsRepo.insert_deposit_address(
                id_user, coin, network, address, index
            ):
                return address
        # Lost every race (or created concurrently): return whatever exists.
        return await DepositsRepo.select_deposit_address(id_user, coin, network)

    @staticmethod
    async def record_deposit_tx(
        txid: str, network: str, coin: str, address: str, id_user: int, amount
    ) -> int | None:
        """Record a detected transfer as pending; return its row id.

        Idempotent by (txid, network): re-recording an already known
        transfer returns the existing row id and never duplicates.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                existing = await session.execute(
                    select(Models.DepositTransaction.id).where(
                        Models.DepositTransaction.txid == txid,
                        Models.DepositTransaction.network == network,
                    )
                )
                row_id = existing.scalar_one_or_none()
                if row_id is not None:
                    return row_id
                try:
                    inserted = await session.execute(
                        insert(Models.DepositTransaction)
                        .values(
                            txid=txid,
                            network=network,
                            coin=coin,
                            address=address,
                            id_user=id_user,
                            amount=amount,
                            status="pending",
                            date=date.today(),
                        )
                        .returning(Models.DepositTransaction.id)
                    )
                    new_id = inserted.scalar_one()
                    await session.commit()
                    return new_id
                except IntegrityError:
                    # Lost a race with a concurrent monitor cycle; the
                    # winning row is committed by now-visible state on
                    # the next read. Fall through to a fresh select in
                    # a new transaction below is overkill -- return None
                    # and let the next cycle retry.
                    logger.debug(
                        "deposit tx %s (%s) recorded concurrently", txid, network
                    )
                    return None
            finally:
                await session.aclose()

    @staticmethod
    async def credit_deposit_tx(deposit_tx_id: int) -> DepositTxInfo | None:
        """Credit a pending deposit exactly once; return its info or None.

        None means: row missing or already credited (safe no-op).
        Balance credit, ledger row and the status flip commit in ONE
        transaction guarded by the row lock + status check.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.DepositTransaction)
                    .where(Models.DepositTransaction.id == deposit_tx_id)
                    .with_for_update()
                )
                tx = result.scalar_one_or_none()
                if tx is None or tx.status != "pending":
                    return None
                # Snapshot now: later executes expire ORM attributes.
                tx_id, txid, network, coin = tx.id, tx.txid, tx.network, tx.coin
                address, id_user, amount = tx.address, tx.id_user, tx.amount
                await _credit_balance(session, id_user, coin, amount)
                await _record_ledger(session, id_user, coin, amount, "deposit_onchain")
                flip = await session.execute(
                    update(Models.DepositTransaction)
                    .where(
                        Models.DepositTransaction.id == tx_id,
                        Models.DepositTransaction.status == "pending",
                    )
                    .values(status="credited", credited_date=date.today())
                )
                if flip.rowcount != 1:
                    # Another worker credited first; the row lock made
                    # this unreachable. Roll back defensively so the
                    # balance credit above never commits twice.
                    await session.rollback()
                    return None
                await session.commit()
                return DepositTxInfo(
                    tx_id, txid, network, coin, address, id_user, amount, "credited"
                )
            finally:
                await session.aclose()
