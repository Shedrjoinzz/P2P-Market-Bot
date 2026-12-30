from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import declarative_base

Base = declarative_base()


# Typed rows returned by DExecute select methods. They are tuples, so
# positional access keeps working during migration, but new code should
# prefer attribute access (user.lang_code instead of user[8]).
class UserInfo(NamedTuple):
    id_user: int
    name: str | None
    lastname: str | None
    username: str | None
    positive_reviews: int | None
    negative_reviews: int | None
    date: date | None
    currency: str | None
    lang_code: str | None
    timezone: str | None = None
    p2p_username: str | None = None
    last_seen: datetime | None = None
    wallet_show_zero_balances: bool = False
    withdraw_password_hash: str | None = None
    withdraw_password_required: bool = True
    withdraw_password_attempts: int = 0
    withdraw_password_locked_until: datetime | None = None
    wallet_hide_balances: bool = False


class BanInfo(NamedTuple):
    id_user: int
    description: str | None
    date: date | None


def parse_payment_ids(raw) -> list[int]:
    """Normalise a stored payment-method value to a list of Payments ids.

    New rows store a JSON array ("[3, 7]"); legacy rows are CSV ("3,7").
    Callers may also pass a list/tuple of ids or a single id. Unparseable
    entries are skipped; order is preserved, duplicates removed.
    """
    if raw is None or isinstance(raw, bool):
        return []
    if isinstance(raw, (list, tuple, set)):
        items = list(raw)
    elif isinstance(raw, int):
        items = [raw]
    elif isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                return []
            if not isinstance(parsed, list):
                return []
            items = parsed
        else:
            items = stripped.split(",")
    else:
        return []
    result: list[int] = []
    for item in items:
        if isinstance(item, bool):
            continue
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value not in result:
            result.append(value)
    return result


SUPPORTED_LANG_CODES = frozenset(
    {"ru", "en", "uk", "kk", "es", "uz", "az", "tr", "pt", "id"}
)
DEFAULT_LANG_CODE = "en"


def normalize_lang_code(lang_code) -> str:
    """Return a supported UI language code, falling back to English.

    Values outside the supported set (legacy rows, or forged
    callback_data in the language switcher) must never reach
    _messages[...] indexing in handlers, which would KeyError on
    every screen.
    """
    if isinstance(lang_code, str):
        candidate = lang_code.strip().lower().replace("_", "-").split("-", 1)[0]
        if candidate in SUPPORTED_LANG_CODES:
            return candidate
    return DEFAULT_LANG_CODE


class PaymentInfo(NamedTuple):
    """Order produced by select_payment_info."""

    payment_title: str | None
    payment_type: str | None
    payment_currency: str | None
    payment_method: str | None
    payment_data: str | None


class UserPaymentInfo(NamedTuple):
    """Order produced by select_payments_method(_all=True)."""

    payment_currency: str | None
    payment_data: str | None
    payment_method: str | None
    payment_title: str | None
    payment_type: str | None
    id: int


class P2pMarketInfo(NamedTuple):
    agreement: bool | None
    currency_market: str | None


class OfferInfo(NamedTuple):
    id: int
    crypto: str | None
    currency: str | None
    crypto_rates: Decimal | None
    count: Decimal | None
    payment_method: str | None
    amount_time: int | None
    date: date | None
    advertisement: bool | None
    status: bool | None
    id_user: int
    type_add: str | None
    limit_deals_min: Decimal | None
    limit_deals_max: Decimal | None
    terms: str | None = None
    rate_type: str | None = "fixed"
    rate_premium: Decimal | None = None


class AmountCryptoInfo(NamedTuple):
    count: Decimal | None
    crypto: str | None


class OrderInfo(NamedTuple):
    id: int
    offer_id: int | None
    buyer_id: int | None
    seller_id: int | None
    status: str | None
    type_order: str | None
    crypto: str | None
    currency: str | None
    crypto_rate: Decimal | None
    count: Decimal | None
    amount_fiat: Decimal | None
    payment_id: int | None
    time_deals: int | None
    expires_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


class WithdrawalInfo(NamedTuple):
    id: int
    id_user: int | None
    coin: str | None
    network: str | None
    address: str | None
    amount: Decimal | None
    fee: Decimal | None
    txid: str | None
    status: str | None
    date: date | None
    network_fee: Decimal | None = None
    network_fee_coin: str | None = None


class WithdrawalFeeStatInfo(NamedTuple):
    """One (coin, network, fee asset, status) aggregate row for the
    admin withdrawal-cost view: how much was sent, how much flat fee
    was charged, and how much the chain actually took."""

    coin: str
    network: str
    fee_coin: str | None
    status: str
    count: int
    amount_sum: Decimal
    charged_sum: Decimal
    network_sum: Decimal


class CheckInfo(NamedTuple):
    id: int
    code: str | None
    id_user: int | None
    coin: str | None
    amount: Decimal | None
    status: str | None
    claimed_by_id: int | None
    created_at: datetime | None
    claimed_at: datetime | None
    cancelled_at: datetime | None
    password_hash: str | None = None
    password_attempts: int | None = None


class InvoiceInfo(NamedTuple):
    id: int
    code: str | None
    id_user: int | None
    invoice_type: str | None
    amount_usd: Decimal | None
    status: str | None
    comments_enabled: bool | None
    anonymous_allowed: bool | None
    hidden_message_enabled: bool | None
    hidden_message: str | None
    created_at: datetime | None
    paid_at: datetime | None


class InvoicePaymentInfo(NamedTuple):
    id: int
    invoice_id: int | None
    payer_id: int | None
    coin: str | None
    amount: Decimal | None
    amount_usd: Decimal | None
    comment: str | None
    is_anonymous: bool | None
    created_at: datetime | None


class NotificationSettingsInfo(NamedTuple):
    id_user: int
    news_enabled: bool | None
    news_sound: bool | None
    marketing_enabled: bool | None
    marketing_sound: bool | None
    referral_rewards_enabled: bool | None
    referral_rewards_sound: bool | None
    updated_at: datetime | None


class SweepInfo(NamedTuple):
    id: int
    coin: str | None
    network: str | None
    from_address: str | None
    from_index: int | None
    id_user: int | None
    to_address: str | None
    amount: Decimal | None
    txid: str | None
    status: str | None
    date: date | None


class DepositTxInfo(NamedTuple):
    id: int
    txid: str | None
    network: str | None
    coin: str | None
    address: str | None
    id_user: int | None
    amount: Decimal | None
    status: str | None


class ListingInfo(NamedTuple):
    name: str | None
    status: bool | None
    date: date | None


class Models:
    class Users(Base):
        __tablename__ = "users"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger, unique=True, index=True, nullable=False)
        name = Column(Text)
        lastname = Column(Text)
        username = Column(Text)
        positive_reviews = Column(Integer)
        negative_reviews = Column(Integer)
        date = Column(Date)
        lang_code = Column(Text)
        currency = Column(Text)
        # IANA zone name used to render times for this user ("UTC" for
        # accounts that predate the setting / never picked one).
        timezone = Column(Text, nullable=False, default="UTC", server_default="UTC")
        # Optional public P2P profile username (no leading @).
        p2p_username = Column(Text, unique=True, index=True)
        # Moment the user accepted the terms during onboarding
        # (NULL for accounts registered before onboarding existed).
        terms_accepted_at = Column(DateTime(timezone=True), nullable=True)
        # Last allowed interaction (message/callback) for this user.
        # NULL until the first activity after migration 0018; the
        # public profile omits the last-seen line while it is NULL.
        last_seen = Column(DateTime(timezone=True), nullable=True)
        # Wallet display preference (migration 0020): False (compact
        # default) lists only coins with a positive balance, True lists
        # every listed coin including zero balances. Persisted on the
        # user row so later wallet visits keep the chosen mode.
        wallet_show_zero_balances = Column(
            Boolean, nullable=False, default=False, server_default="0"
        )
        # Optional password gating crypto withdrawals (salted
        # PBKDF2 hash, migration 0022). NULL = no password set;
        # ``withdraw_password_required`` arms the gate. The
        # failure counter + lock timestamp throttle guessing:
        # 3 wrong entries lock password entry for 30 minutes
        # (shared by the withdraw gate and the settings flows).
        withdraw_password_hash = Column(Text, nullable=True)
        withdraw_password_required = Column(
            Boolean, nullable=False, default=True, server_default="1"
        )
        withdraw_password_attempts = Column(
            Integer, nullable=False, default=0, server_default="0"
        )
        withdraw_password_locked_until = Column(DateTime(timezone=True), nullable=True)
        # Wallet privacy (migration 0022): blur amounts on the
        # wallet screen instead of showing them.
        wallet_hide_balances = Column(
            Boolean, nullable=False, default=False, server_default="0"
        )

    class UserBlacklist(Base):
        """One trader blocking another in P2P Market."""

        __tablename__ = "user_blacklist"
        id = Column(Integer, primary_key=True)
        blocker_id = Column(BigInteger, nullable=False, index=True)
        blocked_id = Column(BigInteger, nullable=False, index=True)
        created_at = Column(
            DateTime(timezone=True), server_default=func.now(), nullable=False
        )
        __table_args__ = (
            UniqueConstraint("blocker_id", "blocked_id", name="uq_user_blacklist_pair"),
        )

    class RefSystem(Base):
        __tablename__ = "ref_system"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger)
        id_ref = Column(BigInteger)
        date = Column(Date)

    class BanSystem(Base):
        __tablename__ = "ban_system"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger)
        description = Column(Text)
        date = Column(Date)

    class Deals(Base):
        __tablename__ = "deals"
        id = Column(Integer, primary_key=True)
        id_one = Column(BigInteger)
        id_two = Column(BigInteger)

    class TransactionHistory(Base):
        __tablename__ = "transaction_history"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger)
        name = Column(Text)
        name_partner = Column(Text)
        quantity = Column(BigInteger)
        _type = Column(Integer)

    class CryptocurrencyRates(Base):
        __tablename__ = "cryptocurrency_rates"
        crypto = Column(Text, unique=True, nullable=False)
        id = Column(Integer, primary_key=True, autoincrement=True)
        price = Column(Numeric(24, 8))

    class Listing(Base):
        __tablename__ = "crypto_listing"
        id = Column(Integer, primary_key=True)
        name = Column(Text, unique=True, nullable=False)
        date = Column(Date)
        status = Column(Boolean)

    class CryptoBalance(Base):
        __tablename__ = "crypto_balance"
        __table_args__ = (
            UniqueConstraint("id_user", "crypto", name="uq_crypto_balance_user_crypto"),
        )
        id = Column(Integer, primary_key=True)
        crypto = Column(Text, nullable=False)
        balance = Column(
            Numeric(precision=18, scale=8), nullable=False
        )  # точность 18, масштаб 8
        id_user = Column(BigInteger, nullable=False)

    class LedgerTransaction(Base):
        """Append-only journal of every balance/escrow movement.

        ``amount`` is signed from the user's perspective (negative = debit).
        ``idempotency_key`` is unique when present: replaying the same
        operation (double-tap, Telegram redelivery) must not debit twice.
        """

        __tablename__ = "ledger_transactions"
        id = Column(Integer, primary_key=True, autoincrement=True)
        id_user = Column(BigInteger, nullable=False, index=True)
        crypto = Column(Text, nullable=False)
        amount = Column(Numeric(precision=18, scale=8), nullable=False)
        reason = Column(Text, nullable=False)
        offer_id = Column(Integer, nullable=True, index=True)
        idempotency_key = Column(Text, nullable=True, unique=True)
        created_at = Column(
            DateTime(timezone=True), server_default=func.now(), nullable=False
        )

    class Orders(Base):
        __tablename__ = "orders"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger)  # legacy column: buyer id (kept for compat)
        offer_id = Column(Integer, index=True)
        buyer_id = Column(BigInteger, index=True)
        seller_id = Column(BigInteger, index=True)
        status = Column(
            Text,
            nullable=False,
            default="created",
            server_default="created",
            index=True,
        )
        idempotency_key = Column(Text, nullable=True, unique=True)
        type_order = Column(Text)  # snapshot of offer type_add: "sell" | "buy"
        crypto = Column(Text)
        currency = Column(Text)
        payment_method = Column(Text)  # legacy: str(payment_id)
        payment_id = Column(Integer)
        crypto_rate = Column(Numeric(24, 8))
        count = Column(Numeric(precision=18, scale=8))
        amount_fiat = Column(Numeric(precision=18, scale=8))
        time_deals = Column(Integer)
        limit_deals = Column(Text)
        expires_at = Column(DateTime(timezone=True), index=True)
        created_at = Column(
            DateTime(timezone=True), server_default=func.now(), nullable=False
        )
        updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    class OrderReviews(Base):
        """One party's thumbs-up/down review of a completed deal."""

        __tablename__ = "order_reviews"
        id = Column(Integer, primary_key=True)
        order_id = Column(Integer, nullable=False, index=True)
        from_user_id = Column(BigInteger, nullable=False, index=True)
        to_user_id = Column(BigInteger, nullable=False, index=True)
        rating = Column(Integer, nullable=False)  # 1 positive, -1 negative
        is_anonymous = Column(Boolean, nullable=False, default=False)
        created_at = Column(
            DateTime(timezone=True), server_default=func.now(), nullable=False
        )
        __table_args__ = (
            UniqueConstraint(
                "order_id", "from_user_id", name="uq_order_reviews_order_from"
            ),
        )

    class Advertisement(Base):
        __tablename__ = "advertisement"
        id = Column(Integer, primary_key=True)
        crypto = Column(Text)
        currency = Column(Text)
        crypto_rates = Column(Numeric(24, 8))
        count = Column(Numeric(precision=18, scale=8))
        # JSON array of Payments row ids, e.g. "[3, 7]" (legacy rows may be CSV).
        payment_method = Column(Text)
        amount_time = Column(Integer)
        date = Column(Date)
        advertisement = Column(Boolean)
        status = Column(Boolean)
        id_user = Column(BigInteger)
        type_add = Column(Text)
        limit_deals_min = Column(Numeric(24, 8))
        limit_deals_max = Column(Numeric(24, 8))
        # Free-form deal terms written by the ad creator, shown as a
        # collapsible quote on the ad card (NULL when not provided).
        terms = Column(Text)
        # "fixed" keeps crypto_rates as the ad price; "floating" follows
        # the stored exchange rate plus rate_premium percent. For floating
        # ads crypto_rates holds the latest effective price snapshot; the
        # authoritative deal price is recomputed when an order is created.
        rate_type = Column(Text)
        rate_premium = Column(Numeric(24, 8))

    class Payments(Base):
        __tablename__ = "payments_sell_method"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger)
        payment_method = Column(Text)
        payment_type = Column(Text)
        payment_data = Column(Text)
        payment_title = Column(Text)
        payment_currency = Column(Text)

    class P2PMarketUser(Base):
        __tablename__ = "p2p_market"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger)
        agreement = Column(Boolean)
        currency_market = Column(Text)

    class PaymentsAdmin(Base):
        __tablename__ = "payments"
        id = Column(Integer, primary_key=True)
        name = Column(Text)
        type = Column(Text)
        currency = Column(Text)

    class LimitationsCrypto(Base):
        __tablename__ = "limitations"
        id = Column(Integer, primary_key=True)
        name = Column(Text)
        limit_buy = Column(Numeric(precision=18, scale=8))
        limit_sell = Column(Numeric(precision=18, scale=8))

    class DepositAddress(Base):
        """Per-user on-chain deposit address (HD derivation index)."""

        __tablename__ = "deposit_addresses"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger, nullable=False)
        coin = Column(Text, nullable=False)  # BTC / USDT
        network = Column(Text, nullable=False)  # BTC / TRON
        address = Column(Text, nullable=False, unique=True)
        derivation_index = Column(Integer, nullable=False)
        date = Column(Date, nullable=False)

        __table_args__ = (
            UniqueConstraint(
                "id_user", "coin", "network", name="uq_deposit_address_user_coin"
            ),
        )

    class DepositTransaction(Base):
        """One on-chain transfer seen by the deposit monitor.

        status: pending (seen, awaiting confirmations) -> credited
        (balance credited exactly once, in the same transaction).
        """

        __tablename__ = "deposit_transactions"
        id = Column(Integer, primary_key=True)
        txid = Column(Text, nullable=False)
        network = Column(Text, nullable=False)  # BTC / TRON
        coin = Column(Text, nullable=False)  # BTC / USDT
        address = Column(Text, nullable=False)
        id_user = Column(BigInteger, nullable=False)
        amount = Column(Numeric(precision=18, scale=8), nullable=False)
        status = Column(Text, nullable=False)  # pending | credited
        date = Column(Date, nullable=False)
        credited_date = Column(Date)

        __table_args__ = (
            UniqueConstraint("txid", "network", name="uq_deposit_tx_network"),
        )

    class Withdrawals(Base):
        """User-initiated instant withdrawal from the hot wallet.

        status: processing (debited, awaiting broadcast) -> broadcast
        (txid known) -> completed | failed (refunded exactly once).
        """

        __tablename__ = "withdrawals"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger, nullable=False)
        coin = Column(Text, nullable=False)
        network = Column(Text, nullable=False)
        address = Column(Text, nullable=False)
        amount = Column(Numeric(precision=18, scale=8), nullable=False)
        fee = Column(Numeric(precision=18, scale=8), nullable=False)
        txid = Column(Text)
        status = Column(Text, nullable=False)
        date = Column(Date, nullable=False)
        # Actual chain fee paid by the hot wallet, in the gas asset
        # (BTC/LTC/ETH/TRX). Recorded by the worker: exact for UTXO,
        # estimated at broadcast then refined from the receipt for
        # ETH, from TronGrid tx info for TRON. NULL = not measured.
        network_fee = Column(Numeric(precision=18, scale=8))
        network_fee_coin = Column(Text)

    class Checks(Base):
        """Bearer payment check: prepaid crypto claimable via its link.

        The creator's balance is debited at creation; the code is a
        high-entropy bearer token — whoever presents it (deep link or
        manual activation) is credited instantly, exactly once.
        status: active -> claimed (credited to claimed_by_id)
                             -> cancelled (refunded to the creator).
        """

        __tablename__ = "checks"
        id = Column(Integer, primary_key=True)
        code = Column(Text, nullable=False, unique=True, index=True)
        idempotency_key = Column(Text, nullable=True, unique=True)
        id_user = Column(BigInteger, nullable=False, index=True)
        coin = Column(Text, nullable=False)
        amount = Column(Numeric(precision=18, scale=8), nullable=False)
        status = Column(
            Text,
            nullable=False,
            default="active",
            server_default="active",
            index=True,
        )
        claimed_by_id = Column(BigInteger, nullable=True)
        created_at = Column(
            DateTime(timezone=True), server_default=func.now(), nullable=False
        )
        claimed_at = Column(DateTime(timezone=True), nullable=True)
        cancelled_at = Column(DateTime(timezone=True), nullable=True)
        # Optional creator-set activation password: salted PBKDF2 hash
        # ("salt_hex$digest_hex"), never the plaintext. The recipient
        # must present it to claim; wrong guesses are counted and the
        # check locks after too many of them.
        password_hash = Column(Text, nullable=True)
        password_attempts = Column(
            Integer, nullable=False, default=0, server_default="0"
        )

    class Invoices(Base):
        """Payment-request invoice denominated in USD, payable in any
        supported coin from the payer's internal balance.

        invoice_type: once (single payment, then status=paid) | multi
        (payable repeatedly until deleted). status: active -> paid
        (once only) | cancelled (deleted by the creator).
        """

        __tablename__ = "invoices"
        id = Column(Integer, primary_key=True)
        code = Column(Text, nullable=False, unique=True, index=True)
        idempotency_key = Column(Text, nullable=True, unique=True)
        id_user = Column(BigInteger, nullable=False, index=True)
        invoice_type = Column(Text, nullable=False)
        amount_usd = Column(Numeric(precision=18, scale=8), nullable=False)
        status = Column(
            Text,
            nullable=False,
            default="active",
            server_default="active",
            index=True,
        )
        comments_enabled = Column(
            Boolean, nullable=False, default=True, server_default="1"
        )
        anonymous_allowed = Column(
            Boolean, nullable=False, default=True, server_default="1"
        )
        hidden_message_enabled = Column(
            Boolean, nullable=False, default=False, server_default="0"
        )
        hidden_message = Column(Text, nullable=True)
        created_at = Column(
            DateTime(timezone=True), server_default=func.now(), nullable=False
        )
        paid_at = Column(DateTime(timezone=True), nullable=True)

    class InvoicePayments(Base):
        """One payment against an invoice (multi-use invoices collect many)."""

        __tablename__ = "invoice_payments"
        id = Column(Integer, primary_key=True)
        invoice_id = Column(Integer, nullable=False, index=True)
        payer_id = Column(BigInteger, nullable=False, index=True)
        coin = Column(Text, nullable=False)
        amount = Column(Numeric(precision=18, scale=8), nullable=False)
        amount_usd = Column(Numeric(precision=18, scale=8), nullable=False)
        comment = Column(Text, nullable=True)
        is_anonymous = Column(
            Boolean, nullable=False, default=False, server_default="0"
        )
        idempotency_key = Column(Text, nullable=True, unique=True)
        created_at = Column(
            DateTime(timezone=True), server_default=func.now(), nullable=False
        )

    class BotSettings(Base):
        """Key-value bot settings edited from the admin panel."""

        __tablename__ = "bot_settings"
        key = Column(Text, primary_key=True)
        value = Column(Text, nullable=True)

    class UserNotificationSettings(Base):
        """Per-user notification preferences for the Settings module.

        One lazily-created row per user. Absence of a row means the
        defaults from NotificationSettingsRepo (all categories on,
        sounds off). Sound off maps to Telegram's disable_notification
        (silent delivery) when a covered message is sent.
        """

        __tablename__ = "user_notification_settings"
        id = Column(Integer, primary_key=True)
        id_user = Column(BigInteger, nullable=False, unique=True, index=True)
        news_enabled = Column(Boolean, nullable=False, default=True, server_default="1")
        news_sound = Column(Boolean, nullable=False, default=False, server_default="0")
        marketing_enabled = Column(
            Boolean, nullable=False, default=True, server_default="1"
        )
        marketing_sound = Column(
            Boolean, nullable=False, default=False, server_default="0"
        )
        referral_rewards_enabled = Column(
            Boolean, nullable=False, default=True, server_default="1"
        )
        referral_rewards_sound = Column(
            Boolean, nullable=False, default=False, server_default="0"
        )
        updated_at = Column(
            DateTime(timezone=True),
            server_default=func.now(),
            onupdate=func.now(),
            nullable=False,
        )

    class Sweeps(Base):
        """Automatic consolidation of a user deposit address balance
        into the main wallet. status: processing -> broadcast ->
        completed | failed (funds simply stay; next cycle retries)."""

        __tablename__ = "sweeps"
        id = Column(Integer, primary_key=True)
        coin = Column(Text, nullable=False)
        network = Column(Text, nullable=False)
        from_address = Column(Text, nullable=False)
        from_index = Column(Integer, nullable=False)
        id_user = Column(BigInteger, nullable=False)
        to_address = Column(Text, nullable=False)
        amount = Column(Numeric(precision=18, scale=8), nullable=False)
        txid = Column(Text)
        status = Column(Text, nullable=False)
        date = Column(Date, nullable=False)
