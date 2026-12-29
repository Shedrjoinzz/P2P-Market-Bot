import html
from decimal import Decimal

from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.filters.filter import coin_price_in_fiat, fmt_money_2dp
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages

# (display name, official site) per coin symbol; unknown symbols fall
# back to the bare ticker without a link.
_COIN_INFO = {
    "GRAM": ("Gram", "https://ton.org/"),
    "TON": ("Gram", "https://ton.org/"),
    "USDT": ("Tether", "https://tether.to/"),
    "SOL": ("Solana", "https://solana.com/"),
    "TRX": ("TRON", "https://tron.network/"),
    "BTC": ("Bitcoin", "https://bitcoin.org/"),
    "ETH": ("Ethereum", "https://ethereum.org/"),
    "DOGE": ("Dogecoin", "https://dogecoin.org/"),
    "LTC": ("Litecoin", "https://litecoin.org/"),
    "BNB": ("Binance Coin", "https://binance.org/"),
    "USDC": ("USD Coin", "https://www.centre.io/usdc"),
    "XAUT": ("Tether Gold", "https://gold.tether.to/"),
}

_COIN_ORDER = [
    "GRAM",
    "TON",
    "USDT",
    "SOL",
    "TRX",
    "BTC",
    "ETH",
    "DOGE",
    "LTC",
    "BNB",
    "USDC",
    "XAUT",
]


def _fmt_amount(value) -> str:
    try:
        dec = Decimal(str(value)).quantize(Decimal("0.00000001"))
    except Exception:
        return str(value)
    return format(dec.normalize(), "f")


def build_wallet_rows(currency, balances, listing, rates) -> str:
    """Wallet body: one linked line per listed coin (amount plus the
    fiat equivalent in the user's local currency when priced) and a
    BTC-denominated portfolio total when anything is priced."""
    currency = str(currency or "USD").upper()
    amounts = {}
    for coin, amount in balances or []:
        try:
            amounts[str(coin).upper()] = Decimal(str(amount or 0))
        except Exception:
            continue
    listing = [str(c).upper() for c in (listing or [])]
    ordered = [c for c in _COIN_ORDER if c in listing] + [
        c for c in listing if c not in _COIN_ORDER
    ]

    lines = []
    total = Decimal("0")
    for coin in ordered:
        amount = amounts.get(coin, Decimal("0"))
        name, site = _COIN_INFO.get(coin, (coin, None))
        label = (
            f'<a href="{site}">{html.escape(name)}</a>' if site else html.escape(name)
        )
        line = f"🪙 {label}: {_fmt_amount(amount)} {coin}"
        if amount > 0:
            price = coin_price_in_fiat(coin, currency, rates)
            if price is not None:
                fiat_value = amount * price
                total += fiat_value
                line += f" ({fmt_money_2dp(fiat_value)} {currency})"
        lines.append(line)

    if total > 0:
        btc_price = coin_price_in_fiat("BTC", currency, rates)
        if btc_price:
            lines.append(
                f"≈ {_fmt_amount(total / btc_price)} BTC "
                f"({fmt_money_2dp(total)} {currency})"
            )
    return "\n\n".join(lines)


@router.callback_query(F.data == "wallet")
async def call_wallet(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    rates = {
        symbol: price
        for symbol, price in (await DExecute.select_all_crypto_rates() or [])
    }
    balances = await DExecute.select_all_balances(call.from_user.id)
    listing = await DExecute.select_listing_crypto()

    if not listing:
        return await call.message.edit_text(
            _messages["message"][user.lang_code]["wallet"].format(
                _messages["message"][user.lang_code]["none_balances"]
            ),
            reply_markup=await ikb.selection_wallet(user.lang_code),
        )

    rows = build_wallet_rows(user.currency, balances, listing, rates)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["wallet"].format(rows),
        reply_markup=await ikb.selection_wallet(user.lang_code),
    )
