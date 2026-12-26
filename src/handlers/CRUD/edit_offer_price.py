import logging

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.filters.filter import parse_finite_positive_float
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.states.state import EditOfferPrice, fsm_data
from src.system.message_system import _messages

logger = logging.getLogger(__name__)
from ..user.offers import offer as main_offer


@router.callback_query(
    F.data.startswith("newCryptoRateFixed_"), StateFilter(EditOfferPrice)
)
@router.callback_query(F.data.startswith("offerEditPrice_"))
async def call(call: types.CallbackQuery, state: FSMContext):
    id_offer = int(call.data.split("_")[1])

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    offer = await datapro.processing_select_offer(id_offer, call.from_user.id)

    if offer is None:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    await state.set_state(EditOfferPrice.new_crypto_rate.state)

    _type_add = offer.type_add

    _crypto = offer.crypto

    if offer.currency == "USD":
        _crypto = offer.crypto + "USDT"

    crypto_rate = 0

    _crypto_rate = offer.crypto + offer.currency

    if offer.currency.lower() == "usd" and offer.crypto == "USDT":
        crypto_rate = 1

    if (
        offer.currency.lower() == "usdt"
        and _crypto != "USDT"
        or offer.currency.lower() == "rub"
        or offer.currency.lower() != "usdt"
        and _crypto == "USDT"
    ):
        crypto_rate = await datapro.processing_select_one_crypto_rates(_crypto_rate)

    async with fsm_data(state) as data:
        data["id_offer"] = offer.id
        data["new_crypto_rate"] = crypto_rate
        data["page"] = call.data.split("_")[2]

    if crypto_rate is None:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    if offer.currency.lower() == "usd":
        crypto_rate = f"${crypto_rate}"
    if offer.currency.lower() == "rub":
        crypto_rate = f"{crypto_rate}₽"

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code][
                "select_currency_ad_rate_message"
            ].format(
                offer.currency,
                _messages["message"][user.lang_code][
                    f"select_cryptocurrency_ad_type_message_{_type_add}"
                ],
                offer.crypto,
                crypto_rate,
                offer.crypto,
                crypto_rate,
            ),
            reply_markup=await ikb.edit_offer_crypto_rate(
                user.lang_code,
                "title_fixed_select",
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

    offer = await datapro.processing_select_offer(id_offer, message.from_user.id)

    if offer is None:
        user = await datapro.processing_select_all_info_user(message.from_user.id)
        await state.clear()
        return await message.answer(
            _messages["message"][user.lang_code]["offer_not_found"]
        )

    _type_add = offer.type_add

    call_message = offer.currency

    _crypto = offer.crypto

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
        data["new_crypto_rate"] = user_crypto_rate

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
        reply_markup=await ikb.edit_offer_crypto_rate(
            user.lang_code, False, id_offer, page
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

    updated = await datapro.processing_update_crypto_rates_offer(
        call.from_user.id, id_offer, new_crypto_rate
    )
    await state.clear()

    if not updated:
        user = await datapro.processing_select_all_info_user(call.from_user.id)
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    await main_offer(call)
