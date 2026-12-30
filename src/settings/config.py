"""Настройки бота из переменных окружения / файла .env.

Секреты (токен бота, пароль БД) больше не хранятся в коде.
Порядок загрузки: реальные переменные окружения имеют приоритет над .env.
"""

from __future__ import annotations

import os
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Подгрузить .env, не затирая уже заданные переменные окружения."""
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(path, override=False)
        return
    except ImportError:
        pass  # минимальный fallback-парсер KEY=VALUE ниже

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / ".env")
if Path.cwd() != BASE_DIR:
    _load_dotenv(Path.cwd() / ".env")

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()


def normalize_bot_username(value: str | None) -> str | None:
    """Normalize the optional BOT_USERNAME fallback to a bare username.

    Accepts ``CryptoTestTorgBot``, ``@CryptoTestTorgBot`` and full
    ``t.me/...`` links; returns None for anything that is not a valid
    Telegram username (5-32 chars, starts with a letter), so a typo in
    .env is ignored instead of producing broken links.
    """
    raw = (value or "").strip()
    lower = raw.lower()
    for prefix in (
        "https://t.me/",
        "http://t.me/",
        "t.me/",
        "https://telegram.me/",
        "http://telegram.me/",
        "telegram.me/",
    ):
        if lower.startswith(prefix):
            raw = raw[len(prefix) :]
            break
    raw = raw.lstrip("@").split("/")[0].split("?")[0].strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", raw):
        return raw
    return None


# Optional fallback bot username for deep links, used only when the
# Telegram API (Bot.me, cached by aiogram) cannot be reached. Normally
# leave unset: the API username always matches BOT_TOKEN, even after a
# rename in BotFather, so it cannot drift out of sync with .env.
BOT_USERNAME: str | None = normalize_bot_username(os.getenv("BOT_USERNAME"))


def _parse_admin_ids() -> set[int]:
    """Telegram user ids allowed to use admin commands (/addcoin etc.).

    Empty by default: nobody is an admin until ADMIN_IDS is set explicitly.
    """
    result = set()
    for part in os.getenv("ADMIN_IDS", "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            result.add(int(part))
    return result


ADMIN_IDS: set[int] = _parse_admin_ids()

# Optional: when set, FSM storage uses Redis (survives restarts,
# several bot processes can share state). Unset — in-memory (dev/tests).
REDIS_URL: str | None = os.getenv("REDIS_URL", "").strip() or None

# Optional BIP39 mnemonic (empty passphrase) for HD on-chain deposit
# addresses (BTC/LTC BIP84, USDT on TRON/ETH, ETH, GRAM on TON).
# Unset — on-chain deposits disabled, users fall back to manual
# deposits via support.
# Use a fresh dedicated phrase for this bot only; NEVER commit a real
# phrase, send it in a chat, or use a public example/test phrase.
# Restrict access to the server .env and keep an offline backup.
HD_WALLET_SEED: str | None = os.getenv("HD_WALLET_SEED", "").strip() or None

# Optional TronGrid API key: raises the deposit monitor's rate limits.
TRONGRID_API_KEY: str | None = os.getenv("TRONGRID_API_KEY", "").strip() or None


# Optional Toncenter API key (X-API-Key header): raises the GRAM/TON
# deposit monitor's rate limits (1 RPS without a key).
def _clean_api_key(value: str | None) -> str | None:
    """Strip quotes/whitespace a hand-pasted .env line may add.

    Toncenter treats any deviation as an unknown key (HTTP 401
    "API key does not exist"), so a quoted or line-wrapped paste
    must reach the header byte-identical to the issued key.
    """
    key = (value or "").strip().strip('"').strip("'").strip()
    key = "".join(key.split())
    return key or None


TONCENTER_API_KEY: str | None = _clean_api_key(os.getenv("TONCENTER_API_KEY"))

# Ethereum JSON-RPC endpoint for head-block lookups (deposit monitor
# history comes from the keyless Blockscout API). Override with a
# private node/provider if the default public endpoint is unhealthy.
ETH_RPC_URL: str = (
    os.getenv("ETH_RPC_URL", "").strip() or "https://ethereum-rpc.publicnode.com"
)

# BNB Smart Chain JSON-RPC endpoint (USDT/BEP20 deposits, sweeps
# and withdrawals). Same public-endpoint default pattern as ETH.
BSC_RPC_URL: str = (
    os.getenv("BSC_RPC_URL", "").strip() or "https://bsc-rpc.publicnode.com"
)

# Network confirmations required before an on-chain deposit credits.
DEPOSIT_CONFIRMATIONS_BTC = 3
DEPOSIT_CONFIRMATIONS_TRON = 20
DEPOSIT_CONFIRMATIONS_ETH = 12
DEPOSIT_CONFIRMATIONS_BSC = 12
DEPOSIT_CONFIRMATIONS_LTC = 12

# GRAM (TON) finality is ~seconds, so deposits credit by age instead
# of a block count: a transfer seen in the Toncenter index must be at
# least this many seconds old before it credits.
DEPOSIT_MIN_AGE_TON_SECONDS = 60


def _env_bool(name: str) -> bool:
    """Feature flags: accept true/1/yes/on (any case); unset or anything
    else means off. Writing =1 must not silently keep a feature
    disabled (the withdraw button's "temporarily unavailable" modal
    was exactly that trap)."""
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


# Instant withdrawals from the hot wallet (see withdrawal_worker).
# Disabled by default: enable only after funding the hot addresses
# (see /hotwallet) -- every withdrawal pays a FLAT fee on top of the
# amount (charged to the user's balance); the actual network fee is
# paid from the hot wallet and the difference is house P&L.
WITHDRAWALS_ENABLED: bool = _env_bool("WITHDRAWALS_ENABLED")


WITHDRAW_FEES: dict = {
    ("BTC", "BTC"): Decimal("0.0001"),
    ("USDT", "TRON"): Decimal("0.1"),
    ("ETH", "ETH"): Decimal("0.00042"),
    ("USDT", "ETH"): Decimal("1.0"),
    ("USDT", "BSC"): Decimal("0.5"),
    ("LTC", "LTC"): Decimal("0.001"),
    ("TRX", "TRON"): Decimal("2"),
    ("USDC", "ETH"): Decimal("1"),
    ("XAUT", "ETH"): Decimal("0.001"),
    ("GRAM", "TON"): Decimal("0.05"),
}
WITHDRAW_MIN: dict = {
    "BTC": Decimal("0.0003"),
    "USDT": Decimal("1"),
    "ETH": Decimal("0.002"),
    "LTC": Decimal("0.01"),
    "TRX": Decimal("10"),
    "USDC": Decimal("10"),
    "XAUT": Decimal("0.01"),
    "GRAM": Decimal("1"),
}

# Smallest units the withdraw flow accepts per route. Amounts with
# finer precision are rejected at entry instead of being silently
# truncated when broadcast (the ledger debit would otherwise differ
# from the on-chain amount). ETH is capped at the wallet's accounting
# precision (8dp, matching the Numeric(scale=8) balance columns),
# not the chain's 18.
WITHDRAW_DECIMALS: dict = {
    ("BTC", "BTC"): 8,
    ("LTC", "LTC"): 8,
    ("USDT", "TRON"): 6,
    ("USDT", "ETH"): 6,
    ("USDT", "BSC"): 18,
    ("ETH", "ETH"): 8,
    ("TRX", "TRON"): 6,
    ("USDC", "ETH"): 6,
    ("XAUT", "ETH"): 6,
    ("GRAM", "TON"): 8,
}


def _env_decimal(name: str):
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    return value if value.is_finite() and value > 0 else None


# Optional risk limits (unset = unlimited). WITHDRAW_MAX_<COIN> caps a
# single withdrawal amount; WITHDRAW_DAILY_<COIN> caps the sum of
# amounts (fees excluded) created per user per day. Fee *amounts*
# themselves are a separate pricing decision and stay in WITHDRAW_FEES.
WITHDRAW_MAX_PER_TX: dict = {
    coin: _env_decimal(f"WITHDRAW_MAX_{coin}") for coin in WITHDRAW_MIN
}
WITHDRAW_DAILY_MAX: dict = {
    coin: _env_decimal(f"WITHDRAW_DAILY_{coin}") for coin in WITHDRAW_MIN
}

# P2P Market commission percents shown in Settings -> Fees and limits.
# The order flow currently charges no P2P commission, so both stay 0
# until commission charging is implemented in the orders repo; keep
# the display and the charging logic in sync when that changes.
P2P_BUY_FEE_PERCENT: Decimal = Decimal("0")
P2P_SELL_FEE_PERCENT: Decimal = Decimal("0")

# Minutes the offer owner (the deal acceptor: seller for sell ads,
# buyer for buy ads) has to accept or reject a newly created deal.
# On expiry the deal is cancelled and its reservation is released;
# the payment timer (the ad's amount_time) starts only on acceptance.
DEAL_ACCEPT_TIMEOUT_MINUTES: int = int(os.getenv("DEAL_ACCEPT_TIMEOUT_MINUTES", "10"))

# Sweeps: automatic consolidation of user deposit-address balances
# into the main wallet (BIP44 account 2). A candidate address must
# hold at least the per-coin minimum AND be able to pay its own
# network fee (BTC/ETH-native self-fund; USDT needs TRX on Tron,
# ETH on Ethereum or BNB on BSC at the source address). GRAM and
# USDT-BSC sweep to the HOT wallet (payout float), the rest here.
SWEEPS_ENABLED: bool = _env_bool("SWEEPS_ENABLED")
SWEEP_MIN_BTC: Decimal = Decimal(os.getenv("SWEEP_MIN_BTC", "0.001"))
SWEEP_MIN_USDT: Decimal = Decimal(os.getenv("SWEEP_MIN_USDT", "50"))
# BSC gas is negligible next to Ethereum/Tron transfers, so
# USDT-BSC sweeps use their own much lower minimum.
SWEEP_MIN_USDT_BSC: Decimal = Decimal(os.getenv("SWEEP_MIN_USDT_BSC", "1"))
# Hot-wallet gas refills: when a token balance qualifies for a
# sweep but the source address holds no native coin for gas,
# the hot wallet sends this dust to the source automatically
# (the sweep then runs on a later cycle). The hot wallet must
# itself hold BNB/ETH for the refill to be possible.
SWEEP_GAS_TOPUP_BNB: Decimal = Decimal(os.getenv("SWEEP_GAS_TOPUP_BNB", "0.001"))
SWEEP_GAS_TOPUP_ETH: Decimal = Decimal(os.getenv("SWEEP_GAS_TOPUP_ETH", "0.001"))
SWEEP_MIN_ETH: Decimal = Decimal(os.getenv("SWEEP_MIN_ETH", "0.02"))
SWEEP_MIN_LTC: Decimal = Decimal(os.getenv("SWEEP_MIN_LTC", "0.1"))
SWEEP_MIN_TRX: Decimal = Decimal(os.getenv("SWEEP_MIN_TRX", "10"))
SWEEP_MIN_USDC: Decimal = Decimal(os.getenv("SWEEP_MIN_USDC", "50"))
SWEEP_MIN_XAUT: Decimal = Decimal(os.getenv("SWEEP_MIN_XAUT", "0.01"))
SWEEP_MIN_GRAM: Decimal = Decimal(os.getenv("SWEEP_MIN_GRAM", "1"))
SWEEP_INTERVAL_SECONDS: int = int(os.getenv("SWEEP_INTERVAL_SECONDS", "3600"))


def _build_database_url() -> str | None:
    direct = os.getenv("DATABASE_URL") or os.getenv("DB_URL")
    if direct:
        return direct

    # No silent localhost defaults: either pass DATABASE_URL or provide
    # every POSTGRES_* part explicitly. Credentials are URL-quoted.
    user = os.getenv("POSTGRES_USER") or os.getenv("DB_USER")
    password = os.getenv("POSTGRES_PASSWORD") or os.getenv("DB_PASSWORD")
    host = os.getenv("POSTGRES_HOST") or os.getenv("DB_HOST")
    port = os.getenv("POSTGRES_PORT") or os.getenv("DB_PORT") or "5432"
    name = os.getenv("POSTGRES_DB") or os.getenv("DB_NAME")
    if not user or not password or not host or not name:
        return None

    from urllib.parse import quote

    auth = f"{quote(user, safe='')}:{quote(password, safe='')}"
    return f"postgresql+asyncpg://{auth}@{host}:{port}/{name}"


DATABASE_URL: str | None = _build_database_url()


def require_database_url() -> str:
    """Fail fast with an actionable message instead of a cryptic driver error."""
    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is not set and POSTGRES_* variables are incomplete. "
            "Copy .env.example to .env (cp .env.example .env) and set DATABASE_URL "
            "(e.g. postgresql+asyncpg://user:password@host:5432/dbname), or all of "
            "POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_HOST and POSTGRES_DB."
        )
    return DATABASE_URL


# Обратная совместимость: dbsession/старый код импортируют именно `url`.
url = DATABASE_URL


def require_bot_token() -> str:
    """Fail fast with an actionable message instead of a cryptic aiogram error."""
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is not set. Copy .env.example to .env "
            "(cp .env.example .env) and fill in a fresh token from @BotFather."
        )
    return BOT_TOKEN
