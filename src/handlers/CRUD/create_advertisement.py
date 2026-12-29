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
    amount_balance_min_and_max,
    fmt_fiat_rate,
    parse_finite_positive_float,
    parse_rate_premium,
)
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages

logger = logging.getLogger(__name__)
from src.states.state import AdvertisementState, fsm_data


def _fmt_rate_with_symbol(value, currency) -> str:
    formatted = fmt_fiat_rate(value)
    quote = str(currency or "").strip().upper()
    if quote == "USD":
        return f"🪙 ${formatted}"
    if quote == "RUB":
        return f"🪙 {formatted}₽"
    return f"🪙 {formatted} {quote}".strip()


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


def _rate_message(
    messages, currency, type_add, crypto, exchange_display, price_display
):
    return messages["select_currency_ad_rate_message"].format(
        f"🪙 {str(currency or '').upper()}",
        messages[f"select_cryptocurrency_ad_type_message_{type_add}"],
        crypto,
        exchange_display,
        crypto,
        price_display,
    )


def _floating_message(messages, currency, type_add, crypto, exchange, premium, price):
    return messages["select_currency_ad_rate_floating_message"].format(
        currency=f"🪙 {str(currency or '').upper()}",
        action=messages[f"select_cryptocurrency_ad_type_message_{type_add}"],
        crypto=crypto,
        exchange=_fmt_rate_with_symbol(exchange, currency),
        premium=_premium_text(premium),
        price=_fmt_rate_with_symbol(price, currency),
    )


@router.callback_query(F.data == "create_offer")  # 1
async def advertisement_type(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    offer_volume = await DExecute.select_advertisement(call.from_user.id)

    if offer_volume is not None and len(offer_volume) >= 15:
        return await call.answer(
            _messages["message"][user.lang_code]["max_offer"], show_alert=True
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_type_ad"],
        reply_markup=await ikb.select_create_advertisement_type(user.lang_code),
    )


@router.callback_query(F.data.startswith("createAdvertisement_"))  # 2
async def advertisement_cryptoCurrency(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdvertisementState.id_user.state)
    user = await DExecute.select_user_all_info(call.from_user.id)
    call_message = call.data.split("_")[1]

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_ad"].format(
            _messages["message"][user.lang_code][
                f"select_cryptocurrency_ad_type_message_{call_message}"
            ]
        ),
        reply_markup=await ikb.select_create_advertisement_cryptocurrency(
            user.lang_code, call_message
        ),
    )


@router.callback_query(
    F.data.startswith("selectAdvertisementCryptocurrency_"),
    StateFilter(AdvertisementState.id_user.state),
)  # 4
async def advertisement_Currency(call: types.CallbackQuery, state: FSMContext):
    call_message = call.data.split("_")
    user = await DExecute.select_user_all_info(call.from_user.id)
    crypto_rates = call_message[1] + user.currency.upper().replace("USD", "USDT")

    crypto_rate = 1
    if (
        user.currency == "usd"
        and call_message[1] != "USDT"
        or user.currency == "rub"
        or user.currency != "usd"
        and call_message[1] == "USDT"
    ):
        crypto_rate = await DExecute.select_one_crypto_rates(crypto_rates)

    min_crypto_count_ad, min_currency_count_ad = await amount_balance_min_and_max(
        call_message[1], user.currency, crypto_rate
    )

    if min_crypto_count_ad is None:
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    if call_message[1] == "USDT":
        min_crypto_count_ad = 1

    balance_user = await DExecute.select_one_balance_user(
        call.from_user.id, call_message[1]
    )
    if balance_user is None:
        balance_user = 0

    if float(balance_user) < min_crypto_count_ad and call_message[2] == "sell":
        await state.clear()
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_type_ad"],
            reply_markup=await ikb.select_create_advertisement_type(user.lang_code),
        )

        return await call.answer(
            _messages["message"][user.lang_code][
                "error_show_alert_message_balance"
            ].format(
                min_crypto_count_ad,
                call_message[1],
                min_currency_count_ad,
                user.currency.upper(),
                balance_user,
                call_message[1],
            ),
            show_alert=True,
        )

    await state.set_state(AdvertisementState.crypto.state)

    balance_user = await DExecute.select_one_balance_user(
        call.from_user.id, call_message[1]
    )
    crypto_rate = 1

    async with fsm_data(state) as data:
        data["id_user"] = call.from_user.id
        data["type_add"] = call_message[2]
        data["crypto"] = call_message[1]

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_currency_ad_type_message"].format(
            _messages["message"][user.lang_code][
                f"select_cryptocurrency_ad_type_message_{call_message[2]}"
            ],
            call_message[1],
        ),
        reply_markup=await ikb.select_create_advertisement_currency(
            user.lang_code, call_message[2]
        ),
    )


@router.callback_query(
    F.data.startswith("selectAdvertisementCurrency_"),
    StateFilter(AdvertisementState.crypto.state),
)  # 4
async def advertisement_Currency_rate(call: types.CallbackQuery, state: FSMContext):
    call_message = call.data.split("_")

    user = await DExecute.select_user_all_info(call.from_user.id)

    count_payments = await DExecute.select_count_payments_user(call.from_user.id)

    if not count_payments:
        await state.clear()
        return await call.message.edit_text(
            _messages["message"][user.lang_code]["error_payment_ad"].format(
                call_message[1].upper()
            ),
            reply_markup=await ikb.advertisement_add_payment(user.lang_code),
        )

    await state.set_state(AdvertisementState.crypto_rates.state)

    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        data["currency"] = call_message[1].upper()
        _crypto = data["crypto"]

    crypto_rate = await _current_exchange_rate(_crypto, call_message[1])
    if crypto_rate is None:
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    async with fsm_data(state) as data:
        data["rate_type"] = RATE_TYPE_FIXED
        data["rate_premium"] = None
        data["crypto_rates"] = crypto_rate

    rate_display = _fmt_rate_with_symbol(crypto_rate, call_message[1])
    await call.message.edit_text(
        _rate_message(
            _messages["message"][user.lang_code],
            call_message[1],
            _type_add,
            _crypto,
            rate_display,
            rate_display,
        ),
        reply_markup=await ikb.select_create_advertisement_currency_rate(
            user.lang_code, RATE_TYPE_FIXED
        ),
    )


@router.callback_query(
    F.data == "crypto_rate_fixed", StateFilter(AdvertisementState.crypto_rates.state)
)  # 4 | reset fixed cryptocurrency rate
async def advertisement_user_cryptocurrency_rate(
    call: types.CallbackQuery, state: FSMContext
):
    await state.set_state(AdvertisementState.crypto_rates.state)

    user = await DExecute.select_user_all_info(call.from_user.id)

    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        call_message = data["currency"]
        _crypto = data["crypto"]

    crypto_rate = await _current_exchange_rate(_crypto, call_message)
    if crypto_rate is None:
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    async with fsm_data(state) as data:
        data["rate_type"] = RATE_TYPE_FIXED
        data["rate_premium"] = None
        data["crypto_rates"] = crypto_rate

    rate_display = _fmt_rate_with_symbol(crypto_rate, call_message)
    try:
        await call.message.edit_text(
            _rate_message(
                _messages["message"][user.lang_code],
                call_message,
                _type_add,
                _crypto,
                rate_display,
                rate_display,
            ),
            reply_markup=await ikb.select_create_advertisement_currency_rate(
                user.lang_code, RATE_TYPE_FIXED
            ),
        )
    except Exception:
        logger.debug("Could not refresh fixed-rate message", exc_info=True)


@router.callback_query(
    F.data == "crypto_rate_floating", StateFilter(AdvertisementState.crypto_rates.state)
)  # 4 | switch to floating rate (exchange + percent adjustment)
async def advertisement_user_floating_rate(
    call: types.CallbackQuery, state: FSMContext
):
    await state.set_state(AdvertisementState.crypto_rates.state)

    user = await DExecute.select_user_all_info(call.from_user.id)

    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        call_message = data["currency"]
        _crypto = data["crypto"]
        rate_premium = data.get("rate_premium")

    try:
        premium = Decimal(str(rate_premium or 0))
    except Exception:
        premium = Decimal("0")

    crypto_rate = await _current_exchange_rate(_crypto, call_message)
    if crypto_rate is None:
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    effective_rate = _effective_offer_rate(
        SimpleNamespace(
            crypto_rates=crypto_rate,
            crypto=_crypto,
            currency=call_message,
            rate_type=RATE_TYPE_FLOATING,
            rate_premium=premium,
        ),
        market_rate=crypto_rate,
    )

    async with fsm_data(state) as data:
        data["rate_type"] = RATE_TYPE_FLOATING
        data["rate_premium"] = premium
        data["crypto_rates"] = effective_rate

    try:
        await call.message.edit_text(
            _floating_message(
                _messages["message"][user.lang_code],
                call_message,
                _type_add,
                _crypto,
                crypto_rate,
                premium,
                effective_rate,
            ),
            reply_markup=await ikb.select_create_advertisement_currency_rate(
                user.lang_code, RATE_TYPE_FLOATING
            ),
        )
    except Exception:
        logger.debug("Could not refresh floating-rate message", exc_info=True)


@router.message(StateFilter(AdvertisementState.crypto_rates.state))  # 4
async def advertisement_user_cryptocurrency_rate_message(
    message: types.Message, state: FSMContext
):
    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        call_message = data["currency"]
        _crypto = data["crypto"]
        rate_type = _normalize_rate_type(data.get("rate_type"))

    user = await DExecute.select_user_all_info(message.from_user.id)
    messages = _messages["message"][user.lang_code]

    crypto_rate = await _current_exchange_rate(_crypto, call_message)

    if crypto_rate is None:
        return await message.answer(messages["error_ad_crypto_rate"])

    if rate_type == RATE_TYPE_FLOATING:
        premium = parse_rate_premium(message.text)
        if premium is None:
            return await message.answer(messages["error_floating_rate_premium"])
        effective_rate = _effective_offer_rate(
            SimpleNamespace(
                crypto_rates=crypto_rate,
                crypto=_crypto,
                currency=call_message,
                rate_type=RATE_TYPE_FLOATING,
                rate_premium=premium,
            ),
            market_rate=crypto_rate,
        )
        async with fsm_data(state) as data:
            data["rate_type"] = RATE_TYPE_FLOATING
            data["rate_premium"] = premium
            data["crypto_rates"] = effective_rate
        return await message.answer(
            _floating_message(
                messages,
                call_message,
                _type_add,
                _crypto,
                crypto_rate,
                premium,
                effective_rate,
            ),
            reply_markup=await ikb.select_create_advertisement_currency_rate(
                user.lang_code, RATE_TYPE_FLOATING
            ),
        )

    _call_message = call_message.lower()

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
        data["rate_premium"] = None
        data["crypto_rates"] = user_crypto_rate

    await message.answer(
        _rate_message(
            messages,
            call_message,
            _type_add,
            _crypto,
            _fmt_rate_with_symbol(crypto_rate, call_message),
            _fmt_rate_with_symbol(user_crypto_rate, call_message),
        ),
        reply_markup=await ikb.select_create_advertisement_currency_rate(
            user.lang_code, RATE_TYPE_FIXED
        ),
    )
