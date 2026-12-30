"""Settings -> Fees and limits (read-only tariffs screen).

Root asks for a section (Wallet / P2P Market), mirroring the
reference bots. Everything shown is read from the live sources:

- wallet: effective ``WITHDRAW_FEES`` (admin-panel override from
  bot_settings when set, else the config value) and ``WITHDRAW_MIN``
  from config, routes in ``coin_registry`` (deposits currently
  have no minimum);
- P2P: commission percents from config (0 until order-flow charging
  exists), the fiat ad-volume range from ``filters.limits`` for the
  user's bot currency, and the optional admin-set maximum ad volume
  per coin (``LimitationsCrypto``) when one is configured.
"""

import logging
from decimal import Decimal

from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.filters.filter import limits as fiat_limits
from src.handlers.keyboards import inline_keyboards as ikb
from src.settings.config import (
    P2P_BUY_FEE_PERCENT,
    P2P_SELL_FEE_PERCENT,
    WITHDRAW_FEES,
    WITHDRAW_MIN,
)
from src.system import coin_registry
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

_COIN_NAMES = {
    "BTC": "Bitcoin",
    "USDT": "Tether",
    "ETH": "Ethereum",
}

_FALLBACK_RANGES = {
    "RUB": (100, 5_000_000),
    "USD": (2, 100_000),
}


def _fmt(amount) -> str:
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return format(dec.normalize(), "f")


def _fmt_range_amount(value) -> str:
    return f"{int(value):,}".replace(",", " ")


async def _user_lang(call):
    user = await DExecute.select_user_all_info(call.from_user.id)
    if user is None:
        return None, normalize_lang_code(call.from_user.language_code)
    lang_code = user.lang_code if user.lang_code in _messages["message"] else "en"
    return user, lang_code


def _text(key, lang_code, **fmt) -> str:
    return _messages["message"][lang_code][key].format(**fmt)


def _wallet_coins() -> list:
    coins = []
    for coin, _network in coin_registry.ROUTES:
        if coin not in coins:
            coins.append(coin)
    return coins


async def _p2p_coins() -> list:
    listed = await DExecute.select_listing_crypto() or []
    coins = []
    for coin in listed:
        name = str(coin).strip().upper()
        if name and name not in coins:
            coins.append(name)
    # Fresh DB without a listing yet: fall back to the wallet coins so
    # the screen stays usable instead of showing an empty picker.
    return coins or _wallet_coins()


async def _wallet_view_text(lang_code, coin, network) -> str:
    fee = await DExecute.get_withdraw_fee(coin, network)
    if fee is None:
        fee = WITHDRAW_FEES.get((coin, network), Decimal(0))
    minimum = WITHDRAW_MIN[coin]
    lines = [
        _text(
            "fees_wallet_view_title",
            lang_code,
            coin=coin,
            network=coin_registry.withdraw_label(coin, network),
        ),
        _text("fees_wallet_fee", lang_code, fee=_fmt(fee), coin=coin),
        _text("fees_limits_title", lang_code),
        _text("fees_deposit_no_min", lang_code),
        _text("fees_withdraw_min", lang_code, min=_fmt(minimum), coin=coin),
    ]
    return "\n\n".join([lines[0], lines[1], "\n".join(lines[2:])])


async def _p2p_fiat_range(currency, coin):
    if currency not in _FALLBACK_RANGES:
        currency = "USD"
    rate_key = coin + currency.replace("USD", "USDT")
    if coin == "USDT" and currency == "USD":
        rate = Decimal("1")
    else:
        rate = await DExecute.select_one_crypto_rates(rate_key)
    result = await fiat_limits(currency, coin, rate, Decimal("1"))
    if result[0] is not None and result[1] is not None:
        return int(result[0]), int(result[1]), currency
    low, high = _FALLBACK_RANGES[currency]
    return low, high, currency


async def _p2p_view_text(user, lang_code, coin) -> str:
    currency = str(getattr(user, "currency", None) or "usd").upper()
    low, high, currency = await _p2p_fiat_range(currency, coin)
    lines = [
        _text(
            "fees_p2p_view_title",
            lang_code,
            name=_COIN_NAMES.get(coin, coin),
            coin=coin,
        ),
        _text("fees_p2p_buy", lang_code, percent=_fmt(P2P_BUY_FEE_PERCENT)),
        _text("fees_p2p_sell", lang_code, percent=_fmt(P2P_SELL_FEE_PERCENT)),
        _text(
            "fees_p2p_ad_range",
            lang_code,
            min=_fmt_range_amount(low),
            max=_fmt_range_amount(high),
            currency=currency,
        ),
    ]
    ad_limits = await DExecute.select_limitations_crypto(coin)
    if ad_limits is not None:
        limit_buy, limit_sell = ad_limits
        if limit_buy is not None and limit_sell is not None:
            lines.append(
                _text(
                    "fees_p2p_ad_max",
                    lang_code,
                    buy=_fmt(limit_buy),
                    sell=_fmt(limit_sell),
                    coin=coin,
                )
            )
    return "\n\n".join(lines)


@router.callback_query(F.data == "fees_menu")
async def fees_menu(call: types.CallbackQuery):
    _user, lang_code = await _user_lang(call)
    await call.message.edit_text(
        _text("fees_title", lang_code),
        reply_markup=ikb.fees_menu_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data == "fees_wallet")
async def fees_wallet(call: types.CallbackQuery):
    _user, lang_code = await _user_lang(call)
    await call.message.edit_text(
        _text("fees_wallet_title", lang_code),
        reply_markup=ikb.fees_wallet_coins_keyboard(lang_code, _wallet_coins()),
    )
    await call.answer()


@router.callback_query(F.data.startswith("fees_wallet_coin_"))
async def fees_wallet_coin(call: types.CallbackQuery):
    _user, lang_code = await _user_lang(call)
    coin = call.data[len("fees_wallet_coin_") :]
    networks = coin_registry.withdraw_networks(coin)
    if not networks or coin not in _wallet_coins():
        await call.answer()
        return
    if len(networks) == 1:
        await call.message.edit_text(
            await _wallet_view_text(lang_code, coin, networks[0]),
            reply_markup=ikb.fees_back_keyboard(lang_code, "fees_wallet"),
        )
    else:
        await call.message.edit_text(
            _text("fees_wallet_network_title", lang_code, coin=coin),
            reply_markup=ikb.fees_networks_keyboard(lang_code, coin, networks),
        )
    await call.answer()


@router.callback_query(F.data.startswith("fees_wallet_net_"))
async def fees_wallet_network(call: types.CallbackQuery):
    _user, lang_code = await _user_lang(call)
    parts = call.data[len("fees_wallet_net_") :].split("_", 1)
    if len(parts) != 2:
        await call.answer()
        return
    coin, network = parts
    if not coin_registry.withdrawable(coin, network):
        await call.answer()
        return
    await call.message.edit_text(
        await _wallet_view_text(lang_code, coin, network),
        reply_markup=ikb.fees_back_keyboard(lang_code, f"fees_wallet_coin_{coin}"),
    )
    await call.answer()


@router.callback_query(F.data == "fees_p2p")
async def fees_p2p(call: types.CallbackQuery):
    _user, lang_code = await _user_lang(call)
    await call.message.edit_text(
        _text("fees_p2p_title", lang_code),
        reply_markup=ikb.fees_p2p_coins_keyboard(lang_code, await _p2p_coins()),
    )
    await call.answer()


@router.callback_query(F.data.startswith("fees_p2p_coin_"))
async def fees_p2p_coin(call: types.CallbackQuery):
    user, lang_code = await _user_lang(call)
    coin = call.data[len("fees_p2p_coin_") :].upper()
    if coin not in await _p2p_coins():
        await call.answer()
        return
    await call.message.edit_text(
        await _p2p_view_text(user, lang_code, coin),
        reply_markup=ikb.fees_back_keyboard(lang_code, "fees_p2p"),
    )
    await call.answer()
