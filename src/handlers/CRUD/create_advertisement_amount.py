import logging
from decimal import Decimal

from aiogram import F, exceptions, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database.dbase import DExecute
from src.filters.filter import (
    amount_balance_min_and_max,
    fmt_fiat_rate,
    limits,
    parse_finite_positive_float,
    parse_limit_range,
)
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


def _chosen_rate(data):
    """The ad rate picked at the rate step (fixed price or floating
    effective snapshot), used for volume/limit displays so they match
    the price the ad will actually trade at."""
    try:
        rate = Decimal(str(data.get("crypto_rates")))
    except Exception:
        return None
    return rate if rate > 0 else None


def _fmt_decimal(value) -> str:
    """Human amount: Decimal('100.00000000') -> '100', '64.31660000' -> '64.3166'.

    Quantized to the 8-decimal amounts scale first, so computed products
    like count*rate (157.347111968508) display as 157.34711197.
    """
    try:
        quantized = Decimal(str(value)).quantize(Decimal("0.00000001"))
        return format(quantized.normalize(), "f")
    except Exception:
        return str(value)


from src.states.state import AdvertisementState, fsm_data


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

    user = await DExecute.select_user_all_info(call.from_user.id)

    balance_user = await DExecute.select_one_balance_user(call.from_user.id, _crypto)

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
        crypto_rate = await DExecute.select_one_crypto_rates(crypto_rates)

    # No balance row yet (new coin listed after registration) and/or no
    # stored rate yet (price loop has not run since listing): display 0
    # instead of crashing on float(None).
    balance_value = balance_user if balance_user is not None else 0
    rate_value = crypto_rate if crypto_rate is not None else 0

    balance_rate = ""

    if _type_add == "sell":
        if currency_user_local_bot == "RUB":
            balance_rate = f"{(float(balance_value) * float(rate_value)):.2f}₽"

        if currency_user_local_bot == "USD":
            if _crypto != "USDT":
                balance_rate = f"${(float(balance_value) * float(rate_value)):.2f}"
            else:
                balance_rate = f"${balance_value}"

    await call.message.edit_text(
        _messages["message"][user.lang_code][
            f"message_count_ad_crypto_{_type_add}"
        ].format(
            _crypto,
            _messages["message"][user.lang_code][
                f"select_cryptocurrency_ad_type_message_{_type_add}"
            ],
            balance_value,
            _crypto,
            balance_rate,
        ),
        reply_markup=await ikb.advertisement_amount_user_max(
            user.lang_code, balance_value, _crypto, _type=_type_add
        ),
    )


@router.message(StateFilter(AdvertisementState.count.state))
async def advertisement_amount_user_message(message: types.Message, state: FSMContext):
    user = await DExecute.select_user_all_info(message.from_user.id)

    async with fsm_data(state) as data:
        _type_add = data["type_add"]
        _currency = data["currency"]
        _crypto = data["crypto"]

    balance_user = await DExecute.select_one_balance_user(message.from_user.id, _crypto)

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
        crypto_rate = await DExecute.select_one_crypto_rates(crypto_rates)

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
        crypto_limits = await DExecute.select_limitations_crypto(_crypto)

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

    _display_rate = _chosen_rate(data) or crypto_rate
    if _currency == "RUB":
        max_limit = 5_000_000
        min_limit = 100
        _amount_currency = float(_display_rate) * float(message_amount)
        message_amount_currency = fmt_fiat_rate(_amount_currency) + "₽"

    if _currency == "USD":
        max_limit = 100_000
        min_limit = 2
        _amount_currency = float(_display_rate) * float(message_amount)
        message_amount_currency = "$" + fmt_fiat_rate(_amount_currency)
        if _crypto == "USDT":
            _amount_currency = float(message_amount)
            message_amount_currency = "$" + fmt_fiat_rate(_amount_currency)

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
    user = await DExecute.select_user_all_info(call.from_user.id)
    async with fsm_data(state) as data:
        _currency = data["currency"]
        _crypto = data["crypto"]
        _chosen = _chosen_rate(data)

    crypto_rate = 1
    if (
        _currency == "USD"
        and _crypto != "USDT"
        or _currency == "RUB"
        or _currency != "USD"
        and _crypto == "USDT"
    ):
        crypto_rates = _crypto + _currency.replace("USD", "USDT")
        crypto_rate = await DExecute.select_one_crypto_rates(crypto_rates)

    message_amount = await DExecute.select_one_balance_user(call.from_user.id, _crypto)

    min_limit, max_limit, message_amount_currency, _amount_currency = await limits(
        _currency, _crypto, crypto_rate, message_amount
    )
    if _chosen is not None and message_amount is not None:
        _amount_currency = float(_chosen) * float(message_amount)
        message_amount_currency = (
            "$" + fmt_fiat_rate(_amount_currency)
            if _currency == "USD"
            else fmt_fiat_rate(_amount_currency) + "₽"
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
        _entered_amount = data.get("count")

    user = await DExecute.select_user_all_info(message.from_user.id)

    crypto_rate = 1
    if (
        user.currency == "usd"
        and _crypto != "USDT"
        or user.currency == "rub"
        or user.currency != "usd"
        and _crypto == "USDT"
    ):
        crypto_rates = _crypto + user.currency.upper().replace("USD", "USDT")
        crypto_rate = await DExecute.select_one_crypto_rates(crypto_rates)

    message_amount = await DExecute.select_one_balance_user(
        message.from_user.id, _crypto
    )
    if message_amount is None:
        # No balance row (typical for a BUY ad: the user may never have
        # held this coin). limits() only needs a numeric amount to
        # validate the rate and derive the currency min/max — use the
        # volume entered at the previous step instead of failing.
        message_amount = _entered_amount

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

        # The whole volume must be able to satisfy one minimum order,
        # otherwise the ad can never sell (doc-style guard).
        async with fsm_data(state) as _data:
            _count = _data.get("count")
            _rate = _data.get("crypto_rates")
        if _count is not None and _rate:
            _total_fiat = Decimal(str(_count)) * Decimal(str(_rate))
            _min_dec = Decimal(str(user_min_limit))
            if _total_fiat < _min_dec:
                _min_crypto = _min_dec / Decimal(str(_rate))
                return await message.answer(
                    _messages["message"][user.lang_code][
                        "error_ad_volume_below_limit"
                    ].format(
                        _fmt_decimal(_total_fiat),
                        _currency,
                        _fmt_decimal(_min_dec),
                        _currency,
                        _fmt_decimal(_min_crypto),
                        _crypto,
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
            user.lang_code, message.from_user.id, "none", _currency
        ),
    )


@router.callback_query(
    F.data.startswith("advertisementLimit_"),
    StateFilter(AdvertisementState.limit_deals.state),
)
async def advertisement_limits(call: types.CallbackQuery, state: FSMContext):
    user_limit = call.data.split("_")

    user = await DExecute.select_user_all_info(call.from_user.id)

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

    async with fsm_data(state) as data:
        _count = data.get("count")
        _rate = data.get("crypto_rates")
        _currency = data.get("currency")
        _crypto = data.get("crypto")
    if _count is not None and _rate:
        _total_fiat = Decimal(str(_count)) * Decimal(str(_rate))
        _min_dec = Decimal(str(new_min))
        if _total_fiat < _min_dec:
            _min_crypto = _min_dec / Decimal(str(_rate))
            return await call.answer(
                _messages["message"][user.lang_code][
                    "error_ad_volume_below_limit"
                ].format(
                    _fmt_decimal(_total_fiat),
                    _currency,
                    _fmt_decimal(_min_dec),
                    _currency,
                    _fmt_decimal(_min_crypto),
                    _crypto,
                ),
                show_alert=True,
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
            user.lang_code, call.from_user.id, "none", currency
        ),
    )


@router.callback_query(
    F.data.startswith("advertisementPayment_"),
    StateFilter(AdvertisementState.payment_method.state),
)
async def select_payments_new(call: types.CallbackQuery, state: FSMContext):
    payment_id = call.data.split("_")[1]

    if await DExecute.select_payment_info(call.from_user.id, int(payment_id)) is None:
        user = await DExecute.select_user_all_info(call.from_user.id)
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

        # Assign into the dict: state.update_data() here would be lost,
        # because fsm_data() re-saves its snapshot on exit (the first
        # selection, when the key is absent, used to vanish -> KeyError).
        data["payment_method"] = _payment_method

    async with fsm_data(state) as data:
        _payment_methods = data[
            "payment_method"
        ]  # Получаем обновленный список способов оплаты
        currency = data["currency"]

    user = await DExecute.select_user_all_info(call.from_user.id)

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_payments_method_sell"],
            reply_markup=await ikb.select_advertisement_payment(
                user.lang_code, call.from_user.id, _payment_methods, currency
            ),
        )
    except exceptions.TelegramBadRequest:
        logger.debug("Message not modified")
