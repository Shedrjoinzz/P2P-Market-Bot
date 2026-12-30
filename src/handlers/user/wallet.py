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


def build_wallet_rows(
    currency, balances, listing, rates, active_only=False, hide_balances=False
) -> str:
    """Wallet body: one linked line per listed coin (amount plus the
    fiat equivalent in the user's local currency when priced) and a
    BTC-denominated portfolio total when anything is priced.

    ``hide_balances`` replaces every amount with dots (the wallet
    privacy mode); fiat equivalents and the portfolio total are
    hidden along with the amounts.

    ``active_only`` hides coins without a positive balance (the compact
    wallet mode); the list is then empty when nothing is held.
    """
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
        if active_only and amount <= 0:
            continue
        name, site = _COIN_INFO.get(coin, (coin, None))
        label = (
            f'<a href="{site}">{html.escape(name)}</a>' if site else html.escape(name)
        )
        if hide_balances:
            lines.append(f"🪙 {label}: •••••• {coin}")
            continue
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


async def _show_wallet(call: types.CallbackQuery, user):
    """Render the wallet screen in the mode persisted on the user row:
    only positive balances by default, every listed coin when the user
    picked "show all balances"."""
    messages = _messages["message"][user.lang_code]
    show_zero = bool(getattr(user, "wallet_show_zero_balances", False))

    rates = {
        symbol: price
        for symbol, price in (await DExecute.select_all_crypto_rates() or [])
    }
    balances = await DExecute.select_all_balances(call.from_user.id)
    listing = await DExecute.select_listing_crypto()

    rows = (
        build_wallet_rows(
            user.currency,
            balances,
            listing,
            rates,
            active_only=not show_zero,
            hide_balances=bool(getattr(user, "wallet_hide_balances", False)),
        )
        if listing
        else ""
    )
    await call.message.edit_text(
        messages["wallet"].format(rows or messages["none_balances"]),
        reply_markup=await ikb.selection_wallet(
            user.lang_code, show_zero_balances=show_zero
        ),
    )


@router.callback_query(F.data == "wallet")
async def call_wallet(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    await _show_wallet(call, user)


@router.callback_query(F.data == "wallet_show_all")
async def call_wallet_show_all(call: types.CallbackQuery):
    await DExecute.update_wallet_show_zero_balances(call.from_user.id, True)
    user = await DExecute.select_user_all_info(call.from_user.id)
    await _show_wallet(call, user)


@router.callback_query(F.data == "wallet_active_only")
async def call_wallet_active_only(call: types.CallbackQuery):
    await DExecute.update_wallet_show_zero_balances(call.from_user.id, False)
    user = await DExecute.select_user_all_info(call.from_user.id)
    await _show_wallet(call, user)
