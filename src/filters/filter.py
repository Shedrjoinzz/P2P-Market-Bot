import asyncio
import decimal
import math
import re

from src.database.dbase import DExecute


def _is_valid_rate(crypto_rate) -> bool:
    if crypto_rate is None or isinstance(crypto_rate, bool):
        return False
    try:
        rate = float(crypto_rate)
    except (TypeError, ValueError):
        return False
    return math.isfinite(rate) and rate > 0


_CURRENCY_SUFFIX_RE = re.compile(r"(?iu)(?:rub|usd|eur|uah|руб\.?|грн\.?|долл\.?)$")
_CURRENCY_PREFIX_RE = re.compile(
    r"(?iu)^(?:rub|usd|eur|uah|руб\.?|грн\.?|долл\.?)(?=[+\d])"
)
_CURRENCY_SYMBOLS = "🪙₽$€₴"


def _normalize_numeric_text(text):
    """Normalize a user-typed number to a float()-ready string.

    Users copy the formatted rate from the prompt or type it the Russian
    way: decimal commas, space/grouping separators, currency symbols or
    codes ("62,40", "6 383.10", "🪙 62.40₽", "1,234.56"). Plain float()
    rejects all of those, so normalize before parsing.
    """
    text = text.strip().replace("\u2212", "-")
    text = re.sub(r"\s+", "", text)
    text = text.strip(_CURRENCY_SYMBOLS)
    text = _CURRENCY_SUFFIX_RE.sub("", text)
    text = _CURRENCY_PREFIX_RE.sub("", text)
    text = text.strip(_CURRENCY_SYMBOLS)
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            # 1.234,56 -> dot is grouping, comma is the decimal point.
            text = text.replace(".", "").replace(",", ".")
        else:
            # 1,234.56 -> comma is grouping, dot is the decimal point.
            text = text.replace(",", "")
    elif "," in text:
        if text.count(",") == 1:
            # 62,40 -> decimal comma.
            text = text.replace(",", ".")
        else:
            # 1,234,567 -> comma grouping only.
            text = text.replace(",", "")
    return text


def parse_finite_positive_float(value):
    """Parse user input to a finite float > 0, or return None.

    float() alone happily accepts 'nan'/'inf'/'-inf', whose comparisons are
    all False and which used to slip through every bound check. String
    input is normalized first (see _normalize_numeric_text) so the usual
    Russian/copy-pasted number formats parse too.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = _normalize_numeric_text(value)
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and num > 0 else None


def parse_limit_range(text):
    """Parse a 'min-max' limit string into (min, max) floats, or None."""
    if not isinstance(text, str):
        return None
    parts = text.strip().split("-")
    if len(parts) != 2:
        return None
    low = parse_finite_positive_float(parts[0])
    high = parse_finite_positive_float(parts[1])
    if low is None or high is None or low > high:
        return None
    return low, high


async def filter_decimal(num):
    """Format a Decimal-compatible value without trailing zeros.

    Raises ValueError on invalid input (the old bare ``except: pass`` left
    ``dec`` unbound and crashed with UnboundLocalError). Callers rendering
    legacy DB values should catch ValueError and fall back to str(value).
    """
    try:
        dec = num if isinstance(num, decimal.Decimal) else decimal.Decimal(str(num))
    except (decimal.InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"not a decimal number: {num!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"not a finite decimal number: {num!r}")

    tup = dec.as_tuple()
    delta = len(tup.digits) + tup.exponent
    digits = "".join(str(d) for d in tup.digits)

    if delta <= 0:
        zeros = abs(tup.exponent) - len(tup.digits)
        val = "0." + ("0" * zeros) + digits

    else:
        val = digits[:delta] + ("0" * tup.exponent) + "." + digits[delta:]

    val = val.rstrip("0")

    if val.endswith("."):
        val = val[:-1]

    sign = "-" if dec.is_signed() and dec != 0 else ""
    return sign + val


async def amount_balance_min_and_max(crypto, currency_user, crypto_rate):
    if not _is_valid_rate(crypto_rate):
        # Missing (None) or zero stored rate: callers must handle (None, None)
        # instead of crashing on a division/comparison with None.
        return None, None

    min_crypto_count_ad = None
    min_currency_count_ad = None

    if currency_user == "rub":
        min_crypto_count_ad = 100 / crypto_rate
        min_currency_count_ad = f"{(crypto_rate * min_crypto_count_ad):.2f}₽"

    if currency_user == "usd":
        min_crypto_count_ad = 1 / crypto_rate
        min_currency_count_ad = f"${float(crypto_rate * min_crypto_count_ad):.2f}"

    if crypto == "USDT":
        min_crypto_count_ad = 1

    return min_crypto_count_ad, min_currency_count_ad


async def limits(_currency, _crypto, crypto_rate, message_amount):
    if not _is_valid_rate(crypto_rate):
        # Missing/NaN/infinary stored rate: callers must handle (None, ...).
        return None, None, None, None
    try:
        _amount_value = float(message_amount)
    except (TypeError, ValueError):
        return None, None, None, None
    if not math.isfinite(_amount_value):
        return None, None, None, None

    min_limit = None
    max_limit = None
    _amount_currency = None
    message_amount_currency = None

    if _currency == "RUB":
        min_limit = 100
        max_limit = 5_000_000
        message_amount_currency = f"{(float(crypto_rate) * float(message_amount)):.2f}₽"
        _amount_currency = float(crypto_rate) * float(message_amount)

    if _currency == "USD":
        min_limit = 2
        max_limit = 100_000
        message_amount_currency = f"${(float(crypto_rate) * float(message_amount)):.2f}"
        _amount_currency = float(crypto_rate) * float(message_amount)
        if _crypto == "USDT":
            message_amount_currency = f"${message_amount:.2f}"
            _amount_currency = message_amount

    return min_limit, max_limit, message_amount_currency, _amount_currency


async def one_crypto_rate(crypto, currency):
    crypto_rate = 0

    _crypto_rate = crypto + currency.replace("USD", "USDT")

    if currency.lower() == "usd" and crypto == "USDT":
        crypto_rate = 1

    if (
        (currency.lower() == "usd" and crypto != "USDT")
        or currency.lower() == "rub"
        or (currency.lower() != "usd" and crypto == "USDT")
    ):
        crypto_rate = await DExecute.select_one_crypto_rates(_crypto_rate)

    # None means the symbol is not in cryptocurrency_rates yet; propagate it
    # instead of letting callers do arithmetic on None.
    return crypto_rate


def crypto_rate_from_map(crypto, currency, rates_map):
    """one_crypto_rate lookup against a pre-fetched {symbol: price} map.

    Identical semantics to one_crypto_rate (including the 0 fallback for
    unsupported currency/coin combos and None for not-yet-priced symbols),
    but without a DB round-trip per coin.
    """
    if currency.lower() == "usd" and crypto == "USDT":
        return 1
    if (
        (currency.lower() == "usd" and crypto != "USDT")
        or currency.lower() == "rub"
        or (currency.lower() != "usd" and crypto == "USDT")
    ):
        return rates_map.get(crypto + currency.replace("USD", "USDT"))
    return 0


def coin_price_in_fiat(crypto, currency, rates_map):
    """Price of 1 coin in a fiat currency from a pre-fetched rates map.

    Direct pairs win (coinRUB, coinUSDT for USD, USDT<other fiat>);
    otherwise the USD price is converted through the USDT/fiat pair,
    so every listed coin can be valued in any supported local
    currency. Returns a Decimal or None when no route exists.
    """
    currency = str(currency or "").upper()
    crypto = str(crypto or "").upper()
    if not currency or not crypto:
        return None
    rates_map = rates_map or {}
    if currency == "USD" and crypto == "USDT":
        return decimal.Decimal("1")
    direct = crypto_rate_from_map(crypto, currency, rates_map)
    if direct:
        return decimal.Decimal(str(direct))
    usd_price = crypto_rate_from_map(crypto, "USD", rates_map)
    usdt_fiat = rates_map.get("USDT" + currency)
    if usd_price and usdt_fiat:
        return decimal.Decimal(str(usd_price)) * decimal.Decimal(str(usdt_fiat))
    return None


def fmt_money_2dp(value) -> str:
    """Money with 2 decimals and comma grouping: 1326.2 -> '1,326.20'."""
    dec = decimal.Decimal(str(value)).quantize(decimal.Decimal("0.01"))
    return f"{dec:,.2f}"


def fmt_fiat_rate(value) -> str:
    """Compact fiat-rate display: 6383.1 -> '6 383.10', 26.10926 -> '26.10'.

    Rates of at least one minor unit are truncated (not rounded up) to
    two decimal places and grouped with spaces, matching the market
    buttons; whole-unit rates keep the compact integer form (80,
    3 900 027). Sub-unit rates keep their significant precision instead
    of collapsing to 0.00. None/invalid values render as an em dash.
    """
    if value is None or isinstance(value, bool):
        return "—"
    try:
        dec = (
            value if isinstance(value, decimal.Decimal) else decimal.Decimal(str(value))
        )
    except (decimal.InvalidOperation, ValueError, TypeError):
        return "—"
    if not dec.is_finite():
        return "—"
    if dec == 0:
        return "0.00"
    if abs(dec) < 1:
        return format(dec.normalize(), "f")
    with decimal.localcontext() as ctx:
        ctx.prec = 50
        quantized = dec.quantize(decimal.Decimal("0.01"), rounding=decimal.ROUND_DOWN)
        if quantized == quantized.to_integral_value():
            return f"{int(quantized):,}".replace(",", " ")
    return f"{quantized:,.2f}".replace(",", " ")


def parse_rate_premium(value):
    """Parse a floating-rate adjustment in percent, or return None.

    Accepts forms such as '+1.5', '-2', '1,5' and '1.5%'. The accepted
    range mirrors the manual fixed-price guard: -50%..+50%.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    text = text.replace(",", ".")
    try:
        premium = decimal.Decimal(text)
    except (decimal.InvalidOperation, ValueError, TypeError):
        return None
    if not premium.is_finite():
        return None
    if premium < decimal.Decimal("-50") or premium > decimal.Decimal("50"):
        return None
    return premium
