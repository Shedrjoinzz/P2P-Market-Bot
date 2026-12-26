import html
import logging
import math
import uuid
from datetime import datetime

from aiogram import F, exceptions, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.filters.filter import (
    amount_balance_min_and_max,
    limits,
    parse_finite_positive_float,
    parse_limit_range,
)
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages

logger = logging.getLogger(__name__)
from src.states.state import AdvertisementState, fsm_data


@router.callback_query(F.data == "create_offer")  # 1
async def advertisement_type(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    offer_volume = await datapro.processing_select_advertisement(call.from_user.id)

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
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    call_message = call.data.split("_")[1]

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_ad"].format(
            _messages["message"][user.lang_code][
                f"select_cryptocurrency_ad_type_message_{call_message}"
            ]
        ),
        reply_markup=await ikb.select_create_advertisement_cryptocurrency(
            user.lang_code, datapro, call_message
        ),
    )


@router.callback_query(
    F.data.startswith("selectAdvertisementCryptocurrency_"),
    StateFilter(AdvertisementState.id_user.state),
)  # 4
async def advertisement_Currency(call: types.CallbackQuery, state: FSMContext):
    call_message = call.data.split("_")
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    crypto_rates = call_message[1] + user.currency.upper().replace("USD", "USDT")

    crypto_rate = 1
    if (
        user.currency == "usd"
        and call_message[1] != "USDT"
        or user.currency == "rub"
        or user.currency != "usd"
        and call_message[1] == "USDT"
    ):
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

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

    balance_user = await datapro.processing_select_one_balance_user(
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

    balance_user = await datapro.processing_select_one_balance_user(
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

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    count_payments = await datapro.processing_select_count_payments_user(
        call.from_user.id
    )

    if count_payments is None:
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

    crypto_rates = _crypto + call_message[1].upper().replace(
        "USD", "USDT"
    )  # call_message -> RUB or USD

    crypto_rate = 0

    if call_message[1] == "usd" and _crypto == "USDT":
        crypto_rate = 1

    if (
        call_message[1] == "usd"
        and _crypto != "USDT"
        or call_message[1] == "rub"
        or call_message[1] != "usd"
        and _crypto == "USDT"
    ):
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

    async with fsm_data(state) as data:
        data["crypto_rates"] = crypto_rate

    if call_message[1] == "usd":
        crypto_rate = f"${crypto_rate}"
    if call_message[1] == "rub":
        crypto_rate = f"{crypto_rate}₽"

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_currency_ad_rate_message"].format(
            call_message[1].upper(),
            _messages["message"][user.lang_code][
                f"select_cryptocurrency_ad_type_message_{_type_add}"
            ],
            _crypto,
            crypto_rate,
            _crypto,
            crypto_rate,
        ),
        reply_markup=await ikb.select_create_advertisement_currency_rate(
            user.lang_code, "title_fixed_select"
        ),
    )


@router.callback_query(
    F.data == "crypto_rate_fixed", StateFilter(AdvertisementState.crypto_rates.state)
)  # 4 | reset fixed cryptocurrency rate
async def advertisement_user_cryptocurrency_rate(
    call: types.CallbackQuery, state: FSMContext
):
    await state.set_state(AdvertisementState.crypto_rates.state)

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        call_message = data["currency"]
        _crypto = data["crypto"]

    crypto_rates = _crypto + call_message.replace(
        "USD", "USDT"
    )  # call_message -> RUB or USD

    crypto_rate = ""

    call_message = call_message.lower()

    if call_message == "usd" and _crypto == "USDT":
        crypto_rate = 1

    if (
        call_message == "usd"
        and _crypto != "USDT"
        or call_message == "rub"
        or call_message != "usd"
        and _crypto == "USDT"
    ):
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

    async with fsm_data(state) as data:
        data["crypto_rates"] = crypto_rate

    if call_message == "usd":
        crypto_rate = f"${crypto_rate}"
    if call_message == "rub":
        crypto_rate = f"{crypto_rate}₽"

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code][
                "select_currency_ad_rate_message"
            ].format(
                call_message.upper(),
                _messages["message"][user.lang_code][
                    f"select_cryptocurrency_ad_type_message_{_type_add}"
                ],
                _crypto,
                crypto_rate,
                _crypto,
                crypto_rate,
            ),
            reply_markup=await ikb.select_create_advertisement_currency_rate(
                user.lang_code, "set_title_fixed_select"
            ),
        )
    except Exception:
        logger.debug("Could not refresh fixed-rate message", exc_info=True)


@router.message(StateFilter(AdvertisementState.crypto_rates.state))  # 4
async def advertisement_user_cryptocurrency_rate_message(
    message: types.Message, state: FSMContext
):
    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        call_message = data["currency"]
        _crypto = data["crypto"]

    user = await datapro.processing_select_all_info_user(message.from_user.id)

    crypto_rates = _crypto + call_message.replace(
        "USD", "USDT"
    )  # call_message -> RUB or USD
    crypto_rate = 1
    _call_message = call_message.lower()

    if _call_message == "usd" and _crypto == "USDT":
        crypto_rate = 1
    if (
        _call_message == "usd"
        and _crypto != "USDT"
        or _call_message == "rub"
        or _call_message != "usd"
        and _crypto == "USDT"
    ):
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

    if crypto_rate is None:
        return await message.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"]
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
        if _call_message == "usd":
            min_crypto_rate_symbol_currency = f"${min_crypto_rate:.2f}"
            max_crypto_rate_symbol_currency = f"${max_crypto_rate:.2f}"

        if _call_message == "rub":
            min_crypto_rate_symbol_currency = f"{min_crypto_rate:.2f}₽"
            max_crypto_rate_symbol_currency = f"{max_crypto_rate:.2f}₽"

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
        data["crypto_rates"] = user_crypto_rate

    if _call_message == "usd":
        user_crypto_rate = f"${user_crypto_rate}"
        crypto_rate = f"${crypto_rate}"
    if _call_message == "rub":
        user_crypto_rate = f"{user_crypto_rate}₽"
        crypto_rate = f"{crypto_rate}₽"

    await message.answer(
        _messages["message"][user.lang_code]["select_currency_ad_rate_message"].format(
            call_message,
            _messages["message"][user.lang_code][
                f"select_cryptocurrency_ad_type_message_{_type_add}"
            ],
            _crypto,
            crypto_rate,
            _crypto,
            user_crypto_rate,
        ),
        reply_markup=await ikb.select_create_advertisement_currency_rate(
            user.lang_code, False
        ),
    )


@router.callback_query(
    F.data == "continue", StateFilter(AdvertisementState.crypto_rates.state)
)  # 5
async def advertisement_user_cryptocurrency_count(
    call: types.CallbackQuery, state: FSMContext
):
    await state.set_state(AdvertisementState.count.state)
    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        _crypto = data["crypto"]

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    balance_user = await datapro.processing_select_one_balance_user(
        call.from_user.id, _crypto
    )

    currency_user_local_bot = user.currency.upper()  # RUB or USD

    crypto_rates = _crypto + currency_user_local_bot.replace("USD", "USDT")

    crypto_rate = 1
    if (
        user.currency == "usd"
        and _crypto != "USDT"
        or user.currency == "rub"
        or user.currency != "usd"
        and _crypto == "USDT"
    ):
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

    balance_rate = ""

    if _type_add == "sell":
        if currency_user_local_bot == "RUB":
            balance_rate = f"{(float(balance_user) * crypto_rate):.2f}₽"

        if currency_user_local_bot == "USD":
            if _crypto != "USDT":
                balance_rate = f"${(float(balance_user) * crypto_rate):.2f}"
            else:
                balance_rate = f"${balance_user}"

    await call.message.edit_text(
        _messages["message"][user.lang_code][
            f"message_count_ad_crypto_{_type_add}"
        ].format(
            _crypto,
            _messages["message"][user.lang_code][
                f"select_cryptocurrency_ad_type_message_{_type_add}"
            ],
            balance_user,
            _crypto,
            balance_rate,
        ),
        reply_markup=await ikb.advertisement_amount_user_max(
            user.lang_code, balance_user, _crypto, _type=_type_add
        ),
    )


@router.message(StateFilter(AdvertisementState.count.state))
async def advertisement_amount_user_message(message: types.Message, state: FSMContext):
    user = await datapro.processing_select_all_info_user(message.from_user.id)

    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        _currency = data["currency"]
        _crypto = data["crypto"]

    balance_user = await datapro.processing_select_one_balance_user(
        message.from_user.id, _crypto
    )

    currency_user_local_bot = user.currency.upper()

    crypto_rate = 1

    if (
        user.currency == "usd"
        and _crypto != "USDT"
        or user.currency == "rub"
        or user.currency != "usd"
        and _crypto == "USDT"
    ):
        crypto_rates = _crypto + currency_user_local_bot.replace("USD", "USDT")
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

    min_crypto_count_ad, min_currency_count_ad = await amount_balance_min_and_max(
        _crypto, user.currency, crypto_rate
    )

    if min_crypto_count_ad is None:
        return await message.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"]
        )

    try:
        message_amount = parse_finite_positive_float(message.text)
        if message_amount is None:
            return await message.answer(
                _messages["message"][user.lang_code]["error_ad_crypto_rate"]
            )

        if _type_add == "sell":
            if balance_user is None or message_amount > balance_user:
                return await message.answer(
                    _messages["message"][user.lang_code][
                        "error_message_total_balance_max"
                    ].format(balance_user if balance_user is not None else 0, _crypto)
                )

            if message_amount < min_crypto_count_ad:
                return await message.answer(
                    _messages["message"][user.lang_code][
                        "error_message_total_balance_min"
                    ].format(min_crypto_count_ad, _crypto, min_currency_count_ad)
                )
        else:
            if message_amount < min_crypto_count_ad:
                return await message.answer(
                    _messages["message"][user.lang_code][
                        "error_message_total_balance_min"
                    ].format(min_crypto_count_ad, _crypto, min_currency_count_ad)
                )

        # limitations table semantics: limit_buy / limit_sell are the MAXIMUM
        # crypto volume for buy / sell ads respectively (row optional).
        crypto_limits = await datapro.processing_select_limitations_crypto(_crypto)

        if crypto_limits is not None:
            limit_buy, limit_sell = crypto_limits
            if (
                _type_add == "buy"
                and limit_buy is not None
                and message_amount > float(limit_buy)
            ):
                return await message.answer(
                    _messages["message"][user.lang_code][
                        "error_message_total_buy_max"
                    ].format(float(limit_buy), _crypto)
                )
            if (
                _type_add == "sell"
                and limit_sell is not None
                and message_amount > float(limit_sell)
            ):
                return await message.answer(
                    _messages["message"][user.lang_code][
                        "error_message_total_sell_max"
                    ].format(float(limit_sell), _crypto)
                )

    except Exception:
        logger.exception(
            "Failed to validate advertisement amount from user %s", message.from_user.id
        )
        return await message.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"]
        )
    async with fsm_data(state) as data:
        data["count"] = message_amount

    await state.set_state(AdvertisementState.limit_deals.state)

    min_limit = None
    max_limit = None

    if _currency == "RUB":
        max_limit = 5_000_000
        min_limit = 100
        message_amount_currency = str(crypto_rate * message_amount) + "₽"
        _amount_currency = crypto_rate * float(message_amount)

    if _currency == "USD":
        max_limit = 100_000
        min_limit = 2
        message_amount_currency = "$" + str(crypto_rate * message_amount)
        _amount_currency = crypto_rate * float(message_amount)
        if _crypto == "USDT":
            message_amount_currency = "$" + str(message_amount)

    await message.answer(
        _messages["message"][user.lang_code]["message_limit_ad_orders"].format(
            _currency,
            min_limit,
            message_amount_currency,
            min_limit,
            max_limit,
            message_amount,
            _crypto,
            message_amount_currency,
            min_limit,
            _currency,
            max_limit,
            _currency,
        ),
        reply_markup=await ikb.advertisement_limit(
            user.lang_code, min_limit, _amount_currency, max_limit
        ),
    )


@router.callback_query(
    F.data == "sellAmountAdvertisement_max", StateFilter(AdvertisementState.count.state)
)
async def advertisement_amount_user(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdvertisementState.limit_deals.state)
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    async with fsm_data(state) as data:
        _currency = data["currency"]
        _crypto = data["crypto"]

    crypto_rate = 1
    if (
        _currency == "USD"
        and _crypto != "USDT"
        or _currency == "RUB"
        or _currency != "USD"
        and _crypto == "USDT"
    ):
        crypto_rates = _crypto + _currency.replace("USD", "USDT")
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

    message_amount = await datapro.processing_select_one_balance_user(
        call.from_user.id, _crypto
    )

    min_limit, max_limit, message_amount_currency, _amount_currency = await limits(
        _currency, _crypto, crypto_rate, message_amount
    )

    if min_limit is None:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    async with fsm_data(state) as data:
        data["count"] = message_amount

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_limit_ad_orders"].format(
            _currency,
            min_limit,
            message_amount_currency,
            min_limit,
            max_limit,
            message_amount,
            _crypto,
            message_amount_currency,
            min_limit,
            _currency,
            max_limit,
            _currency,
        ),
        reply_markup=await ikb.advertisement_limit(
            user.lang_code, min_limit, _amount_currency, max_limit
        ),
    )


@router.message(StateFilter(AdvertisementState.limit_deals.state))
async def advertisement_limit_orders(message: types.Message, state: FSMContext):
    async with fsm_data(state) as data:
        _currency = data["currency"]
        _crypto = data["crypto"]

    user = await datapro.processing_select_all_info_user(message.from_user.id)

    crypto_rate = 1
    if (
        user.currency == "usd"
        and _crypto != "USDT"
        or user.currency == "rub"
        or user.currency != "usd"
        and _crypto == "USDT"
    ):
        crypto_rates = _crypto + user.currency.upper().replace("USD", "USDT")
        crypto_rate = await datapro.processing_select_one_crypto_rates(crypto_rates)

    message_amount = await datapro.processing_select_one_balance_user(
        message.from_user.id, _crypto
    )

    try:
        parsed_limits = parse_limit_range(message.text)
        if parsed_limits is None:
            return await message.answer(
                _messages["message"][user.lang_code]["error_ad_limit"].format(_currency)
            )
        user_min_limit, user_max_limit = parsed_limits

        min_limit, max_limit, message_amount_currency, _amount_currency = await limits(
            _currency, _crypto, crypto_rate, message_amount
        )

        if min_limit is None:
            return await message.answer(
                _messages["message"][user.lang_code]["error_ad_limit"].format(_currency)
            )

        if min_limit > user_min_limit:
            return await message.answer(
                _messages["message"][user.lang_code]["error_min_limit"].format(
                    min_limit, _currency
                )
            )

        elif user_min_limit > user_max_limit or min_limit > user_max_limit:
            return await message.answer(
                _messages["message"][user.lang_code]["error_min_max_limit"]
            )

        elif max_limit < user_max_limit:
            return await message.answer(
                _messages["message"][user.lang_code]["error_max_limit"].format(
                    max_limit, _currency
                )
            )

    except Exception:
        logger.exception(
            "Failed to validate deal limits from user %s", message.from_user.id
        )
        return await message.answer(
            _messages["message"][user.lang_code]["error_ad_limit"].format(_currency)
        )

    async with fsm_data(state) as data:
        data["limit_deals"] = [user_min_limit, user_max_limit]
    await state.set_state(AdvertisementState.payment_method.state)

    await message.answer(
        _messages["message"][user.lang_code]["select_payments_method_sell"],
        reply_markup=await ikb.select_advertisement_payment(
            user.lang_code, datapro, message.from_user.id, "none", _currency
        ),
    )


@router.callback_query(
    F.data.startswith("advertisementLimit_"),
    StateFilter(AdvertisementState.limit_deals.state),
)
async def advertisement_limits(call: types.CallbackQuery, state: FSMContext):
    user_limit = call.data.split("_")

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    new_min = (
        parse_finite_positive_float(user_limit[1]) if len(user_limit) > 2 else None
    )
    new_max = (
        parse_finite_positive_float(user_limit[2]) if len(user_limit) > 2 else None
    )
    if new_min is None or new_max is None or new_min > new_max:
        return await call.answer(
            _messages["message"][user.lang_code]["error_min_max_limit"], show_alert=True
        )

    await state.set_state(AdvertisementState.payment_method.state)

    async with fsm_data(state) as data:
        data["limit_deals"] = [
            new_min,
            new_max,
        ]  # добавляем лимиты в виде списка [min, max]
        currency = data["currency"]
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_payments_method_sell"],
        reply_markup=await ikb.select_advertisement_payment(
            user.lang_code, datapro, call.from_user.id, "none", currency
        ),
    )


@router.callback_query(
    F.data.startswith("advertisementPayment_"),
    StateFilter(AdvertisementState.payment_method.state),
)
async def select_payments_new(call: types.CallbackQuery, state: FSMContext):
    payment_id = call.data.split("_")[1]

    if (
        await datapro.processing_select_payment_info(call.from_user.id, int(payment_id))
        is None
    ):
        user = await datapro.processing_select_all_info_user(call.from_user.id)
        return await call.answer(
            _messages["message"][user.lang_code]["payment_not_found"], show_alert=True
        )

    async with fsm_data(state) as data:
        _payment_method = data.get(
            "payment_method", []
        )  # Получаем текущий список способов оплаты

        if payment_id in _payment_method:
            _payment_method.remove(payment_id)  # Удаляем способ оплаты

        elif not payment_id in _payment_method:
            _payment_method.append(payment_id)  # Добавляем новый способ оплаты

        await state.update_data(
            payment_method=_payment_method
        )  # Обновляем состояние с новым списком способов оплаты

    async with fsm_data(state) as data:
        _payment_methods = data[
            "payment_method"
        ]  # Получаем обновленный список способов оплаты
        currency = data["currency"]

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_payments_method_sell"],
            reply_markup=await ikb.select_advertisement_payment(
                user.lang_code, datapro, call.from_user.id, _payment_methods, currency
            ),
        )
    except exceptions.TelegramBadRequest:
        logger.debug("Message not modified")


@router.callback_query(
    F.data == "continue_advertisement",
    StateFilter(AdvertisementState.payment_method.state),
)
async def call_continue_advertisement(call: types.CallbackQuery, state: FSMContext):
    async with fsm_data(state) as data:
        selected_payments = data.get("payment_method") or []
        ad_currency = data.get("currency", "")

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    if not selected_payments:
        return await call.answer(
            _messages["message"][user.lang_code]["error_payment_ad"].format(
                str(ad_currency).upper()
            ),
            show_alert=True,
        )

    await state.set_state(AdvertisementState.amount_time.state)
    async with fsm_data(state) as data:
        data["amount_time"] = 15

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_time_deals"],
            reply_markup=await ikb.select_timer_deals(user.lang_code, "timerDeals_15"),
        )
    except exceptions.TelegramBadRequest:
        logger.debug("Message not modified")


@router.callback_query(
    F.data.startswith("timerDeals_"), StateFilter(AdvertisementState.amount_time.state)
)
async def call_continue_advertisement(call: types.CallbackQuery, state: FSMContext):
    _timer = call.data.split("_")[1]

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    async with fsm_data(state) as data:
        data["amount_time"] = int(_timer)

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_time_deals"],
            reply_markup=await ikb.select_timer_deals(user.lang_code, call.data),
        )
    except exceptions.TelegramBadRequest:
        logger.debug("Message not modified")


@router.callback_query(
    F.data == "continue_timer_deals", StateFilter(AdvertisementState.amount_time.state)
)
async def call_verification_and_confirmation(
    call: types.CallbackQuery, state: FSMContext
):
    await state.set_state(AdvertisementState.date.state)
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    async with fsm_data(state) as data:
        _type = data["type_add"]
        crypto = data["crypto"]
        currency = data["currency"]
        crypto_rates = data["crypto_rates"]
        count = data["count"]
        limit_deals = data["limit_deals"]  # list deals limit
        payment_method = data["payment_method"]
        amount_time = data["amount_time"]
        data["date"] = datetime.now().date()
        data["advertisement"] = False
        data["status"] = False
        if not data.get("create_idempotency_key"):
            data["create_idempotency_key"] = uuid.uuid4().hex

    payment_records = await datapro.processing_select_payments_by_ids(
        call.from_user.id, payment_method
    )

    _payment_method = ""

    for number, payment in enumerate(payment_method):
        try:
            pay = payment_records.get(int(payment))
        except (TypeError, ValueError):
            continue
        if pay is None:
            continue
        account_number = "*" + pay.payment_data[-4:] if pay.payment_data else ""
        _payment_method += (
            f"{number+1}) {html.escape(str(pay.payment_method or ''))} "
            f"{html.escape(account_number)}\n"
        )

    _amount_time = ""

    if amount_time == 15 or amount_time == 30:
        _amount_time = _messages["button"][user.lang_code]["time_min"].format(
            amount_time
        )

    if amount_time == 1:
        _amount_time = _messages["button"][user.lang_code]["time_hour"].format(
            amount_time
        )

    _type_add = _messages["button"][user.lang_code][_type]

    await call.message.edit_text(
        _messages["message"][user.lang_code]["verification_and_confirmation"].format(
            _type_add,
            crypto,
            currency,
            crypto_rates,
            currency,
            count,
            crypto,
            limit_deals[0],
            currency,
            float(limit_deals[1]),
            currency,
            _payment_method,
            _amount_time,
        ),
        reply_markup=await ikb.create_offer_user(user.lang_code),
    )


@router.callback_query(
    F.data == "create_p2p_offer_user", StateFilter(AdvertisementState.date.state)
)
async def call_create_offer(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdvertisementState.advertisement.state)
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    async with fsm_data(state) as data:
        crypto = data["crypto"]
        type_add = data["type_add"]
        currency = data["currency"]
        crypto_rates = data["crypto_rates"]
        count = data["count"]
        limit_deals = data["limit_deals"]  # list deals limit
        payment_method = data["payment_method"]
        amount_time = data["amount_time"]
        date = data["date"]
        advertisement = data["advertisement"]
        status = data["status"]
        idempotency_key = data.get("create_idempotency_key")

    # FSM holds payment ids as strings; the DB layer validates ownership,
    # stores JSON and applies the idempotency key atomically with escrow.
    payment_method = [int(p) for p in payment_method]

    # Escrow is settled inside this call's single transaction: for sell ads the
    # amount is atomically debited (balance >= count) together with the insert.
    # False means insufficient balance / no balance row — nothing was created.
    created = await datapro.processing_add_advertisement(
        crypto,
        currency,
        crypto_rates,
        count,
        payment_method,
        amount_time,
        date,
        advertisement,
        status,
        call.from_user.id,
        type_add,
        limit_deals,
        idempotency_key=idempotency_key,
    )
    if not created:
        await state.clear()
        balance_user = await datapro.processing_select_one_balance_user(
            call.from_user.id, crypto
        )
        return await call.answer(
            _messages["message"][user.lang_code]["error_insufficient_balance"].format(
                balance_user if balance_user is not None else 0, crypto
            ),
            show_alert=True,
        )

    await state.clear()
    await call.answer(
        _messages["message"][user.lang_code]["alert_success_create_offer"],
        show_alert=False,
    )
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_type_ad"],
        reply_markup=await ikb.select_create_advertisement_type(user.lang_code),
    )


@router.callback_query(
    F.data == "Advertisement_cancel", StateFilter(AdvertisementState)
)
async def call_cancel_state(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(None)

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_type_ad"],
        reply_markup=await ikb.select_create_advertisement_type(user.lang_code),
    )
