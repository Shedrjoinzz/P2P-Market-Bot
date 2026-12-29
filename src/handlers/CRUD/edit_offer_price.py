import logging
from decimal import Decimal
from types import SimpleNamespace

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database._common import (
    RATE_TYPE_FIXED,
    RATE_TYPE_FLOATING,
    _effective_offer_rate,
    _normalize_rate_type,
)
from src.database.dbase import DExecute
from src.filters.filter import (
    fmt_fiat_rate,
    parse_finite_positive_float,
    parse_rate_premium,
)
from src.handlers.keyboards import inline_keyboards as ikb
from src.states.state import EditOfferPrice, fsm_data
from src.system.message_system import _messages

logger = logging.getLogger(__name__)
from ..user.offers import offer as main_offer


def _fmt_rate_with_symbol(value, currency) -> str:
    formatted = fmt_fiat_rate(value)
    quote = str(currency or "").strip().upper()
    if quote == "USD":
        return f"🪙 ${formatted}"
    if quote == "RUB":
        return f"{formatted}₽"
    return f"{formatted} {quote}".strip()


def _premium_text(premium) -> str:
    try:
        value = Decimal(str(premium or 0))
    except Exception:
        value = Decimal("0")
    sign = "+" if value > 0 else ""
    return f"{sign}{format(value.normalize(), 'f')}%"


async def _current_exchange_rate(crypto, currency):
    quote = str(currency or "").strip().upper()
    if quote == "USD" and str(crypto or "").upper() == "USDT":
        return Decimal("1")
    symbol = str(crypto or "") + quote.replace("USD", "USDT")
    return await DExecute.select_one_crypto_rates(symbol)


def _fixed_text(messages, offer, exchange, price):
    return messages["select_currency_ad_rate_message"].format(
        f"🪙 {str(offer.currency or '').upper()}",
        messages[f"select_cryptocurrency_ad_type_message_{offer.type_add}"],
        offer.crypto,
        _fmt_rate_with_symbol(exchange, offer.currency),
        offer.crypto,
        _fmt_rate_with_symbol(price, offer.currency),
    )


def _floating_text(messages, offer, exchange, premium, price):
    return messages["select_currency_ad_rate_floating_message"].format(
        currency=f"🪙 {str(offer.currency or '').upper()}",
        action=messages[f"select_cryptocurrency_ad_type_message_{offer.type_add}"],
        crypto=offer.crypto,
        exchange=_fmt_rate_with_symbol(exchange, offer.currency),
        premium=_premium_text(premium),
        price=_fmt_rate_with_symbol(price, offer.currency),
    )


def _effective(exchange, offer, premium):
    return _effective_offer_rate(
        SimpleNamespace(
            crypto_rates=exchange,
            crypto=offer.crypto,
            currency=offer.currency,
            rate_type=RATE_TYPE_FLOATING,
            rate_premium=premium,
        ),
        market_rate=exchange,
    )


@router.callback_query(
    F.data.startswith("newCryptoRateFixed_"), StateFilter(EditOfferPrice)
)
@router.callback_query(
    F.data.startswith("newCryptoRateFloating_"), StateFilter(EditOfferPrice)
)
@router.callback_query(F.data.startswith("offerEditPrice_"))
async def call(call: types.CallbackQuery, state: FSMContext):
    id_offer = int(call.data.split("_")[1])

    user = await DExecute.select_user_all_info(call.from_user.id)

    offer = await DExecute.select_offer(id_offer, call.from_user.id)

    if offer is None:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    await state.set_state(EditOfferPrice.new_crypto_rate.state)

    if call.data.startswith("newCryptoRateFloating_"):
        requested_type = RATE_TYPE_FLOATING
    elif call.data.startswith("newCryptoRateFixed_"):
        requested_type = RATE_TYPE_FIXED
    else:
        requested_type = _normalize_rate_type(getattr(offer, "rate_type", None))

    crypto_rate = await _current_exchange_rate(offer.crypto, offer.currency)
    if crypto_rate is None:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    try:
        premium = Decimal(str(getattr(offer, "rate_premium", None) or 0))
    except Exception:
        premium = Decimal("0")
    effective_rate = (
        _effective(crypto_rate, offer, premium)
        if requested_type == RATE_TYPE_FLOATING
        else crypto_rate
    )

    async with fsm_data(state) as data:
        data["id_offer"] = offer.id
        data["new_crypto_rate"] = effective_rate
        data["rate_type"] = requested_type
        data["new_rate_premium"] = (
            premium if requested_type == RATE_TYPE_FLOATING else None
        )
        data["page"] = call.data.split("_")[2]

    messages = _messages["message"][user.lang_code]
    text = (
        _floating_text(messages, offer, crypto_rate, premium, effective_rate)
        if requested_type == RATE_TYPE_FLOATING
        else _fixed_text(messages, offer, crypto_rate, crypto_rate)
    )
    try:
        await call.message.edit_text(
            text,
            reply_markup=await ikb.edit_offer_crypto_rate(
                user.lang_code,
                requested_type,
                offer.id,
                int(call.data.split("_")[2]),
            ),
        )
    except Exception:
        logger.debug("Could not refresh edit-rate message", exc_info=True)


@router.message(StateFilter(EditOfferPrice.new_crypto_rate.state))  # 4
async def advertisement_user_cryptocurrency_rate_message(
    message: types.Message, state: FSMContext
):

    async with fsm_data(state) as data:
        id_offer = data["id_offer"]
        page = data["page"]
        rate_type = _normalize_rate_type(data.get("rate_type"))

    offer = await DExecute.select_offer(id_offer, message.from_user.id)

    if offer is None:
        user = await DExecute.select_user_all_info(message.from_user.id)
        await state.clear()
        return await message.answer(
            _messages["message"][user.lang_code]["offer_not_found"]
        )

    _type_add = offer.type_add

    call_message = offer.currency

    _crypto = offer.crypto

    user = await DExecute.select_user_all_info(message.from_user.id)
    messages = _messages["message"][user.lang_code]

    crypto_rate = await _current_exchange_rate(_crypto, call_message)
    _call_message = call_message.lower()

    if crypto_rate is None:
        return await message.answer(messages["error_ad_crypto_rate"])

    if rate_type == RATE_TYPE_FLOATING:
        premium = parse_rate_premium(message.text)
        if premium is None:
            return await message.answer(messages["error_floating_rate_premium"])
        effective_rate = _effective(crypto_rate, offer, premium)
        async with fsm_data(state) as data:
            data["rate_type"] = RATE_TYPE_FLOATING
            data["new_rate_premium"] = premium
            data["new_crypto_rate"] = effective_rate
        return await message.answer(
            _floating_text(messages, offer, crypto_rate, premium, effective_rate),
            reply_markup=await ikb.edit_offer_crypto_rate(
                user.lang_code, RATE_TYPE_FLOATING, id_offer, page
            ),
        )

    crypto_rate_devision = crypto_rate / 2
    min_crypto_rate = crypto_rate - crypto_rate_devision
    max_crypto_rate = crypto_rate + crypto_rate_devision
    min_crypto_rate_symbol_currency = ""
    max_crypto_rate_symbol_currency = ""

    try:
        user_crypto_rate = parse_finite_positive_float(message.text)
        if user_crypto_rate is None:
            raise ValueError("rate must be a finite positive number")
        min_crypto_rate_symbol_currency = _fmt_rate_with_symbol(
            min_crypto_rate, _call_message
        )
        max_crypto_rate_symbol_currency = _fmt_rate_with_symbol(
            max_crypto_rate, _call_message
        )

        if user_crypto_rate < min_crypto_rate or user_crypto_rate > max_crypto_rate:
            return await message.answer(
                _messages["message"][user.lang_code][
                    "message_ad_min_and_max_crypto_rate"
                ].format(
                    min_crypto_rate_symbol_currency, max_crypto_rate_symbol_currency
                )
            )

    except Exception:
        logger.exception("Invalid crypto rate input from user %s", message.from_user.id)
        return await message.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"]
        )

    async with fsm_data(state) as data:
        data["rate_type"] = RATE_TYPE_FIXED
        data["new_rate_premium"] = None
        data["new_crypto_rate"] = user_crypto_rate

    await message.answer(
        _fixed_text(messages, offer, crypto_rate, user_crypto_rate),
        reply_markup=await ikb.edit_offer_crypto_rate(
            user.lang_code, RATE_TYPE_FIXED, id_offer, page
        ),
    )


@router.callback_query(
    F.data.startswith("saveEditPrice_"),
    StateFilter(EditOfferPrice.new_crypto_rate.state),
)
async def call_save_edit_price(call: types.CallbackQuery, state: FSMContext):
    async with fsm_data(state) as data:
        id_offer = data["id_offer"]
        new_crypto_rate = data["new_crypto_rate"]
        rate_type = data.get("rate_type")
        rate_premium = data.get("new_rate_premium")

    updated = await DExecute.update_crypto_rates_offer(
        call.from_user.id,
        id_offer,
        new_crypto_rate,
        rate_type=rate_type,
        rate_premium=rate_premium,
    )
    await state.clear()

    if not updated:
        user = await DExecute.select_user_all_info(call.from_user.id)
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    await main_offer(call)
