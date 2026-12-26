import logging

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.filters.filter import (
    amount_balance_min_and_max,
    parse_finite_positive_float,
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
