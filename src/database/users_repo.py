"""Users, bans, balances, referrals and user preferences."""

import asyncio
import json
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from src.system import check_crypto
from src.system.timezones import (
    default_timezone_for_lang,
    is_valid_timezone,
    normalize_timezone,
)

from ._common import (
    ORDER_ACTIVE_STATUSES,
    ORDER_CANCELLED,
    ORDER_COMPLETED,
    ORDER_CREATED,
    ORDER_DISPUTED,
    ORDER_EXPIRED,
    ORDER_PAID,
    _credit_balance,
    _debit_balance_conditional,
    _has_active_orders,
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

_P2P_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")


def normalize_p2p_username(value) -> str | None:
    """Validate a public P2P username: 5-32 chars, Latin letters,
    digits and underscore, starting with a letter (leading "@" is
    stripped). Returns the normalized name or None when invalid."""
    if not isinstance(value, str):
        return None
    candidate = value.strip().lstrip("@")
    return candidate if _P2P_USERNAME_RE.match(candidate) else None


# Random anonymous P2P names: assigned at registration (and lazily
# for legacy users) so market lists/deals never have to fall back
# to the trader's real Telegram name or handle.
_P2P_NAME_ONSETS = (
    "quiet",
    "brave",
    "swift",
    "calm",
    "bright",
    "dark",
    "golden",
    "silver",
    "rapid",
    "gentle",
    "bold",
    "clever",
    "happy",
    "lucky",
    "solar",
    "lunar",
    "amber",
    "ivory",
    "onyx",
    "velvet",
    "misty",
    "frosty",
    "wild",
    "free",
)
_P2P_NAME_CORES = (
    "fox",
    "owl",
    "wolf",
    "bear",
    "hawk",
    "lynx",
    "orca",
    "panda",
    "tiger",
    "falcon",
    "otter",
    "raven",
    "cobra",
    "viper",
    "bison",
    "moose",
    "heron",
    "elk",
    "ibex",
    "koala",
    "puma",
    "gecko",
)


def generate_p2p_name() -> str:
    """One random valid P2P username candidate (uniqueness is the
    caller's retry loop against the unique column)."""
    return (
        f"{secrets.choice(_P2P_NAME_ONSETS)}"
        f"{secrets.choice(_P2P_NAME_CORES)}"
        f"{secrets.randbelow(1000)}"
    )


_WITHDRAW_PASSWORD_MAX_ATTEMPTS = 3
_WITHDRAW_PASSWORD_LOCK_MINUTES = 30


class UsersRepo:
    """See module docstring; methods are plain functions on the class (called via the DExecute facade)."""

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
                        normalize_timezone(
                            getattr(user, "timezone", None),
                            fallback=default_timezone_for_lang(user.lang_code),
                        ),
                        getattr(user, "p2p_username", None),
                        getattr(user, "last_seen", None),
                        bool(getattr(user, "wallet_show_zero_balances", False)),
                        getattr(user, "withdraw_password_hash", None),
                        bool(getattr(user, "withdraw_password_required", True)),
                        int(getattr(user, "withdraw_password_attempts", 0) or 0),
                        getattr(user, "withdraw_password_locked_until", None),
                        bool(getattr(user, "wallet_hide_balances", False)),
                    )
            finally:
                await session.aclose()

    async def select_user_display_names(id_users) -> dict:
        """{telegram id: display name} for market lists and deal screens.

        Preference mirrors the P2P profile: public @p2p_username, then
        first/last name, then Telegram username, then the numeric id.
        Unknown users are simply absent from the result.
        """
        ids = [i for i in dict.fromkeys(id_users or []) if i is not None]
        if not ids:
            return {}
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users).where(Models.Users.id_user.in_(ids))
                )
                rows = [
                    (
                        user.id_user,
                        getattr(user, "p2p_username", None),
                        user.name,
                        user.lastname,
                        user.username,
                    )
                    for user in result.scalars().all()
                ]
            finally:
                await session.aclose()
        names = {}
        for id_user, p2p_name, name, lastname, username in rows:
            if not p2p_name:
                # Anonymous by default: legacy users who never set a
                # name get a random one on first display instead of
                # leaking their real Telegram name/handle in lists.
                p2p_name = await UsersRepo.assign_random_p2p_username(id_user)
            if p2p_name:
                names[id_user] = p2p_name
                continue
            full_name = " ".join(part for part in (name, lastname) if part).strip()
            if full_name:
                names[id_user] = full_name
            elif username:
                names[id_user] = username.lstrip("@")
            else:
                names[id_user] = str(id_user)
        return names

    async def is_user_ban(id_user: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.BanSystem).where(Models.BanSystem.id_user == id_user)
                )
                user = result.scalar_one_or_none()

                if user:
                    return BanInfo(user.id_user, user.description, user.date)
            finally:
                await session.aclose()

    async def add_new_user(args: tuple) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                lang_code = normalize_lang_code(args[7])
                values = dict(
                    id_user=args[0],
                    name=args[1],
                    lastname=args[2],
                    username=args[3],
                    positive_reviews=args[4],
                    negative_reviews=args[5],
                    date=args[6],
                    lang_code=lang_code,
                    currency=args[8],
                    timezone=normalize_timezone(
                        args[10] if len(args) > 10 else None,
                        fallback=default_timezone_for_lang(lang_code),
                    ),
                    last_seen=datetime.now(timezone.utc),
                )
                if len(args) > 9:
                    values["terms_accepted_at"] = args[9]
                await session.execute(insert(Models.Users).values(**values))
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

    async def add_in_ban_user(id_user: int, description: str, days: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(
                    insert(Models.BanSystem).values(
                        id_user=id_user,
                        description=description,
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
        id_user: int, description: str, days: int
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
                    .values(description=description, date=new_expiry)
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

    async def select_all_balances(id_user: int) -> list:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.CryptoBalance).where(
                        Models.CryptoBalance.id_user == id_user
                    )
                )
                return [(row[0].crypto, row[0].balance) for row in result.all()]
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

    async def sum_balances_by_crypto() -> dict:
        """{crypto: total internal balance owed to users}."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(
                        Models.CryptoBalance.crypto,
                        func.coalesce(func.sum(Models.CryptoBalance.balance), 0),
                    ).group_by(Models.CryptoBalance.crypto)
                )
                return {
                    str(crypto).upper(): Decimal(str(total or 0))
                    for crypto, total in result.all()
                }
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

    async def select_all_user_ids() -> list:
        """Every registered user id (admin broadcast recipients)."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Users.id_user))
                return list(result.scalars().all())
            finally:
                await session.aclose()

    async def select_admin_stats() -> dict:
        """Counters for the admin panel home screen."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                users = (
                    await session.execute(
                        select(func.count()).select_from(Models.Users)
                    )
                ).scalar_one()
                active_orders = (
                    await session.execute(
                        select(func.count())
                        .select_from(Models.Orders)
                        .where(Models.Orders.status.in_(ORDER_ACTIVE_STATUSES))
                    )
                ).scalar_one()
                disputes = (
                    await session.execute(
                        select(func.count())
                        .select_from(Models.Orders)
                        .where(Models.Orders.status == ORDER_DISPUTED)
                    )
                ).scalar_one()
                coins = (
                    await session.execute(
                        select(func.count())
                        .select_from(Models.Listing)
                        .where(Models.Listing.status == True)
                    )
                ).scalar_one()
                return {
                    "users": int(users or 0),
                    "active_orders": int(active_orders or 0),
                    "disputes": int(disputes or 0),
                    "coins": int(coins or 0),
                }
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

    async def get_user_timezone(id_user: int) -> str:
        """Stored IANA zone for the user, or the language default.

        Unknown users and rows without a valid stored zone fall back
        to the representative zone for their UI language (UTC for
        English/unknown), matching what new registrations receive.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users.timezone, Models.Users.lang_code).where(
                        Models.Users.id_user == id_user
                    )
                )
                row = result.first()
                if row is None:
                    return default_timezone_for_lang(None)
                stored, lang_code = row
                if stored and is_valid_timezone(stored):
                    return stored.strip()
                return default_timezone_for_lang(lang_code)
            finally:
                await session.aclose()

    async def update_timezone_user_bot(id_user: int, timezone_name: str) -> bool:
        """Persist the user's IANA zone; False for invalid names or
        users that do not exist."""
        if not is_valid_timezone(timezone_name):
            logger.warning(
                "Refused invalid timezone %r for user %s", timezone_name, id_user
            )
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(timezone=timezone_name.strip())
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def update_wallet_show_zero_balances(
        id_user: int, show_zero_balances: bool
    ) -> bool:
        """Persist the wallet display preference; False for unknown users.

        False = only positive balances (compact default), True = every
        listed coin including zero balances.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(wallet_show_zero_balances=bool(show_zero_balances))
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def update_wallet_hide_balances(id_user: int, hide_balances: bool) -> bool:
        """Persist the wallet balance-hiding preference (blur mode)."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(wallet_hide_balances=bool(hide_balances))
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def set_withdraw_password_hash(id_user: int, password_hash: str) -> bool:
        """Store a new withdrawal password hash and arm the gate.

        Setting a password always enables the requirement and
        clears any failure counter / lockout.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(
                        withdraw_password_hash=password_hash,
                        withdraw_password_required=True,
                        withdraw_password_attempts=0,
                        withdraw_password_locked_until=None,
                    )
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def clear_withdraw_password(id_user: int) -> bool:
        """Remove the withdrawal password, disarm the gate, clear lockout.

        Used by the owner's remove flow and the admin /resetpin reset.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(
                        withdraw_password_hash=None,
                        withdraw_password_required=False,
                        withdraw_password_attempts=0,
                        withdraw_password_locked_until=None,
                    )
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def set_withdraw_password_required(id_user: int, required: bool) -> bool:
        """Arm/disarm the withdrawal password gate (hash must exist)."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(withdraw_password_required=bool(required))
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def record_withdraw_password_failure(id_user: int):
        """Count a wrong password entry; lock after too many failures.

        Returns ``(locked_until, attempts_left)``: on the
        ``_WITHDRAW_PASSWORD_MAX_ATTEMPTS``-th consecutive failure the
        counter resets and ``locked_until`` is set ~30 minutes out.
        Unknown user -> ``(None, 0)``.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users).where(Models.Users.id_user == id_user)
                )
                user = result.scalar_one_or_none()
                if user is None:
                    return None, 0
                attempts = int(getattr(user, "withdraw_password_attempts", 0) or 0) + 1
                if attempts >= _WITHDRAW_PASSWORD_MAX_ATTEMPTS:
                    locked_until = datetime.now(timezone.utc) + timedelta(
                        minutes=_WITHDRAW_PASSWORD_LOCK_MINUTES
                    )
                    await session.execute(
                        update(Models.Users)
                        .where(Models.Users.id_user == id_user)
                        .values(
                            withdraw_password_attempts=0,
                            withdraw_password_locked_until=locked_until,
                        )
                    )
                    await session.commit()
                    return locked_until, 0
                await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(withdraw_password_attempts=attempts)
                )
                await session.commit()
                return None, _WITHDRAW_PASSWORD_MAX_ATTEMPTS - attempts
            finally:
                await session.aclose()

    async def record_withdraw_password_success(id_user: int) -> bool:
        """Reset the failure counter after a correct password entry."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(
                        withdraw_password_attempts=0,
                        withdraw_password_locked_until=None,
                    )
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def touch_user_last_seen(
        id_user: int, seen_at=None, min_interval_seconds: int = 300
    ) -> bool:
        """Record one allowed user interaction in ``users.last_seen``.

        Called by ThrottlingMiddleware for updates that passed the ban
        and throttle checks. Writes are throttled in the database layer:
        a fresh timestamp (< min_interval_seconds old) is left alone so
        rapid navigation does not turn every tap into an UPDATE.
        Returns True only when the row was actually updated (False for
        unknown users and throttled touches).
        """
        now = seen_at or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users.last_seen).where(
                        Models.Users.id_user == id_user
                    )
                )
                row = result.first()
                if row is None:
                    return False
                current = row[0]
                if current is not None:
                    if current.tzinfo is None:
                        current = current.replace(tzinfo=timezone.utc)
                    if min_interval_seconds > 0 and now - current < timedelta(
                        seconds=min_interval_seconds
                    ):
                        return False
                await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(last_seen=now)
                )
                await session.commit()
                return True
            finally:
                await session.aclose()

    async def set_p2p_username(id_user: int, username) -> str:
        """Set the public P2P username. Returns "ok", "invalid",
        "taken" (another user holds the name) or "missing"."""
        normalized = normalize_p2p_username(username)
        if normalized is None:
            return "invalid"
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    update(Models.Users)
                    .where(Models.Users.id_user == id_user)
                    .values(p2p_username=normalized)
                )
                if result.rowcount == 0:
                    return "missing"
                await session.commit()
                return "ok"
            except IntegrityError:
                return "taken"
            finally:
                await session.aclose()

    async def assign_random_p2p_username(id_user: int, force: bool = False):
        """Give the user a random anonymous P2P name when they have none.

        An existing name is kept unless force=True (the dice button
        on the set-username screen). Returns the user's current
        name, or None when the user does not exist.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users.id_user, Models.Users.p2p_username).where(
                        Models.Users.id_user == id_user
                    )
                )
                row = result.first()
            finally:
                await session.aclose()
        if row is None:
            return None
        current = row[1]
        if current and not force:
            return current
        for _attempt in range(12):
            candidate = generate_p2p_name()
            if candidate == current:
                continue
            outcome = await UsersRepo.set_p2p_username(id_user, candidate)
            if outcome == "ok":
                return candidate
            if outcome == "missing":
                return None
        return current

    async def select_user_by_p2p_username(username: str):
        """UserInfo by public P2P name (case-insensitive), or None."""
        normalized = normalize_p2p_username(username)
        if normalized is None:
            return None
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users.id_user).where(
                        func.lower(Models.Users.p2p_username) == normalized.lower()
                    )
                )
                id_user = result.scalar_one_or_none()
            finally:
                await session.aclose()
        if id_user is None:
            return None
        return await UsersRepo.select_user_all_info(id_user)

    async def add_user_to_blacklist(blocker_id: int, blocked_id: int) -> str:
        """Block a trader. Returns "ok", "self", "not_found" or
        "already" (the pair is already on the list)."""
        try:
            blocker_id = int(blocker_id)
            blocked_id = int(blocked_id)
        except (TypeError, ValueError):
            return "not_found"
        if blocker_id == blocked_id:
            return "self"
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                users_result = await session.execute(
                    select(Models.Users.id_user).where(
                        Models.Users.id_user.in_([blocker_id, blocked_id])
                    )
                )
                found = set(users_result.scalars().all())
                if blocker_id not in found or blocked_id not in found:
                    return "not_found"
                await session.execute(
                    insert(Models.UserBlacklist).values(
                        blocker_id=blocker_id, blocked_id=blocked_id
                    )
                )
                await session.commit()
                return "ok"
            except IntegrityError:
                return "already"
            finally:
                await session.aclose()

    async def remove_user_from_blacklist(blocker_id: int, blocked_id: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    delete(Models.UserBlacklist).where(
                        Models.UserBlacklist.blocker_id == blocker_id,
                        Models.UserBlacklist.blocked_id == blocked_id,
                    )
                )
                changed = result.rowcount == 1
                await session.commit()
                return changed
            finally:
                await session.aclose()

    async def select_user_blacklist(blocker_id: int) -> list:
        """Blocked Telegram ids for the user, oldest first."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.UserBlacklist.blocked_id)
                    .where(Models.UserBlacklist.blocker_id == blocker_id)
                    .order_by(Models.UserBlacklist.id)
                )
                return [int(value) for value in result.scalars().all()]
            finally:
                await session.aclose()

    async def is_user_blacklisted(blocker_id: int, blocked_id: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.UserBlacklist.id).where(
                        Models.UserBlacklist.blocker_id == blocker_id,
                        Models.UserBlacklist.blocked_id == blocked_id,
                    )
                )
                return result.scalar_one_or_none() is not None
            finally:
                await session.aclose()
