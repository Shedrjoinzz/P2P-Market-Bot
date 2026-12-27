"""Payment checks: bearer-link instant transfers between users.

Creation debits the creator in the same transaction as the check row
(conditional debit — insufficient funds create nothing). The check
``code`` is a high-entropy bearer token: whoever presents it (deep
link or manual activation) credits it exactly once — the claim flips
``active -> claimed`` under the row lock, so concurrent claims cannot
double-credit. Cancelling an active check refunds the creator exactly
once, mirroring the withdrawal/refund discipline.
"""

import hashlib
import hmac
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
from .model import CheckInfo, Models

logger = logging.getLogger(__name__)

CHECK_ACTIVE = "active"
CHECK_CLAIMED = "claimed"
CHECK_CANCELLED = "cancelled"

# Wrong password guesses tolerated before a password-protected check
# locks (the creator can still cancel it for a refund).
CHECK_MAX_PASSWORD_ATTEMPTS = 10
_PBKDF2_ITERATIONS = 200_000


def _check_info(row) -> CheckInfo:
    # Snapshot fields: ORM attributes expire on later flushes.
    return CheckInfo(
        row.id,
        row.code,
        row.id_user,
        row.coin,
        row.amount,
        row.status,
        row.claimed_by_id,
        row.created_at,
        row.claimed_at,
        row.cancelled_at,
        row.password_hash,
        row.password_attempts,
    )


def hash_check_password(password: str) -> str:
    """Salted PBKDF2 hash ("salt_hex$digest_hex") for a check password."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS
    )
    return f"{salt.hex()}${digest.hex()}"


def verify_check_password(password: str | None, stored: str | None) -> bool:
    if not password or not stored:
        return False
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS
    )
    return hmac.compare_digest(candidate, expected)


class ChecksRepo:
    @staticmethod
    async def _select_by_idempotency_key(idempotency_key: str) -> CheckInfo | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Checks).where(
                        Models.Checks.idempotency_key == idempotency_key
                    )
                )
                row = result.scalar_one_or_none()
                return _check_info(row) if row is not None else None
            finally:
                await session.aclose()

    @staticmethod
    async def create_check(
        id_user: int,
        coin: str,
        amount,
        idempotency_key: str | None = None,
        password_hash: str | None = None,
    ) -> CheckInfo | None:
        """Debit the creator and open an active check. None if broke/invalid.

        ``idempotency_key`` makes creation replay-safe (double-tap on
        the confirm button): the same key returns the original check
        instead of debiting twice.
        """
        amount_dec = _to_decimal(amount)
        coin = str(coin or "").strip().upper()
        if amount_dec is None or amount_dec <= 0 or not coin:
            return None

        for _attempt in range(5):
            code = secrets.token_hex(18)
            pool = await create_session_pool()
            try:
                async with pool.begin() as session:
                    try:
                        if idempotency_key:
                            existing = await session.execute(
                                select(Models.Checks).where(
                                    Models.Checks.idempotency_key == idempotency_key
                                )
                            )
                            existing_row = existing.scalar_one_or_none()
                            if existing_row is not None:
                                return _check_info(existing_row)
                        debited = await _debit_balance_conditional(
                            session, id_user, coin, amount_dec
                        )
                        if not debited:
                            return None
                        inserted = await session.execute(
                            insert(Models.Checks)
                            .values(
                                code=code,
                                idempotency_key=idempotency_key,
                                id_user=id_user,
                                coin=coin,
                                amount=amount_dec,
                                status=CHECK_ACTIVE,
                                password_hash=password_hash,
                                password_attempts=0,
                            )
                            .returning(Models.Checks)
                        )
                        info = _check_info(inserted.scalar_one())
                        await _record_ledger(
                            session,
                            id_user,
                            coin,
                            -amount_dec,
                            "check_create",
                            idempotency_key=(
                                f"check_create:{idempotency_key or info.id}"
                            ),
                        )
                        await session.commit()
                        return info
                    finally:
                        await session.aclose()
            except IntegrityError:
                # Unique race on code/idempotency_key/ledger key: resolve
                # to the pre-existing check when replaying a key,
                # otherwise retry with a fresh code.
                if idempotency_key:
                    existing = await ChecksRepo._select_by_idempotency_key(
                        idempotency_key
                    )
                    if existing is not None:
                        return existing
                continue
        return None

    @staticmethod
    async def select_check_by_code(code: str) -> CheckInfo | None:
        code = str(code or "").strip()
        if not code:
            return None
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Checks).where(Models.Checks.code == code)
                )
                row = result.scalar_one_or_none()
                return _check_info(row) if row is not None else None
            finally:
                await session.aclose()

    @staticmethod
    async def select_check(check_id: int) -> CheckInfo | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Checks).where(Models.Checks.id == check_id)
                )
                row = result.scalar_one_or_none()
                return _check_info(row) if row is not None else None
            finally:
                await session.aclose()

    @staticmethod
    async def select_user_checks(id_user: int) -> list:
        """The creator's checks, newest first."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Checks)
                    .where(Models.Checks.id_user == id_user)
                    .order_by(Models.Checks.id.desc())
                )
                return [_check_info(row) for row in result.scalars().all()]
            finally:
                await session.aclose()

    @staticmethod
    async def claim_check(
        code: str, claimer_id: int, password: str | None = None
    ) -> tuple[str, CheckInfo | None]:
        """Credit ``claimer_id`` from an active check, exactly once.

        Returns (result, info): ``ok`` (credited now), ``own`` (the
        creator cannot claim their own check), ``already_claimed``,
        ``cancelled``, ``password_required`` / ``wrong_password`` /
        ``locked`` for password-protected checks, or ``not_found``.
        A missing password (plain claim button) never counts as a
        wrong guess; a presented wrong password is counted and locks
        the check after CHECK_MAX_PASSWORD_ATTEMPTS.
        """
        code = str(code or "").strip()
        if not code:
            return "not_found", None
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Checks)
                    .where(Models.Checks.code == code)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None:
                    return "not_found", None
                info = _check_info(row)
                if info.id_user == claimer_id:
                    return "own", info
                if info.status == CHECK_CLAIMED:
                    return "already_claimed", info
                if info.status == CHECK_CANCELLED:
                    return "cancelled", info
                if info.status != CHECK_ACTIVE:
                    return "not_found", info

                if info.password_hash:
                    attempts = info.password_attempts or 0
                    if attempts >= CHECK_MAX_PASSWORD_ATTEMPTS:
                        return "locked", info
                    if password is None:
                        return "password_required", info
                    if not verify_check_password(password, info.password_hash):
                        await session.execute(
                            update(Models.Checks)
                            .where(Models.Checks.id == info.id)
                            .values(
                                password_attempts=Models.Checks.password_attempts + 1
                            )
                        )
                        await session.commit()
                        return (
                            "wrong_password",
                            info._replace(password_attempts=attempts + 1),
                        )

                await _credit_balance(session, claimer_id, info.coin, info.amount)
                await _record_ledger(
                    session,
                    claimer_id,
                    info.coin,
                    info.amount,
                    "check_claim",
                    idempotency_key=f"check_claim:{info.id}",
                )
                claimed_at = datetime.now(timezone.utc)
                flipped = await session.execute(
                    update(Models.Checks)
                    .where(
                        Models.Checks.id == info.id,
                        Models.Checks.status == CHECK_ACTIVE,
                    )
                    .values(
                        status=CHECK_CLAIMED,
                        claimed_by_id=claimer_id,
                        claimed_at=claimed_at,
                    )
                )
                if flipped.rowcount != 1:
                    await session.rollback()
                    return "already_claimed", info
                await session.commit()
                return (
                    "ok",
                    info._replace(
                        status=CHECK_CLAIMED,
                        claimed_by_id=claimer_id,
                        claimed_at=claimed_at,
                    ),
                )
            finally:
                await session.aclose()

    @staticmethod
    async def cancel_check(check_id: int, id_user: int) -> tuple[str, CheckInfo | None]:
        """Refund an active check to its creator, exactly once.

        Returns (result, info): ``ok``, ``already_claimed``,
        ``already_cancelled``, ``forbidden`` (not the creator), or
        ``not_found``.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Checks)
                    .where(Models.Checks.id == check_id)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None:
                    return "not_found", None
                info = _check_info(row)
                if info.id_user != id_user:
                    return "forbidden", info
                if info.status == CHECK_CLAIMED:
                    return "already_claimed", info
                if info.status == CHECK_CANCELLED:
                    return "already_cancelled", info
                if info.status != CHECK_ACTIVE:
                    return "not_found", info

                await _credit_balance(session, info.id_user, info.coin, info.amount)
                await _record_ledger(
                    session,
                    info.id_user,
                    info.coin,
                    info.amount,
                    "check_cancel",
                    idempotency_key=f"check_cancel:{info.id}",
                )
                cancelled_at = datetime.now(timezone.utc)
                flipped = await session.execute(
                    update(Models.Checks)
                    .where(
                        Models.Checks.id == info.id,
                        Models.Checks.status == CHECK_ACTIVE,
                    )
                    .values(status=CHECK_CANCELLED, cancelled_at=cancelled_at)
                )
                if flipped.rowcount != 1:
                    await session.rollback()
                    return "already_claimed", info
                await session.commit()
                return (
                    "ok",
                    info._replace(status=CHECK_CANCELLED, cancelled_at=cancelled_at),
                )
            finally:
                await session.aclose()
