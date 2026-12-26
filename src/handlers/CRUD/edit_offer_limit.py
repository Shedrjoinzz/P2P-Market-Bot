import logging

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.filters.filter import (
    limits,
    one_crypto_rate,
    parse_finite_positive_float,
    parse_limit_range,
)
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.states.state import EditOfferLimit, fsm_data
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


@router.callback_query(F.data.startswith("offerEditLimits_"))
async def advertisement_limit(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(EditOfferLimit.new_limit_deals.state)
    call_msg = call.data.split("_")

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    offer = await datapro.processing_select_offer(int(call_msg[1]), call.from_user.id)

    if offer is None:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    async with fsm_data(state) as data:
        data["id_offer"] = int(call_msg[1])
        data["page"] = int(call_msg[2])

    _currency = offer.currency
    _crypto = offer.crypto

    crypto_rate = await one_crypto_rate(_crypto, _currency, datapro)

    message_amount = offer.count

    min_limit, max_limit, message_amount_currency, _amount_currency = await limits(
        _currency, _crypto, crypto_rate, message_amount
    )

    if min_limit is None:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_limit_ad_orders"].format(
            _currency,
            min_limit,
            _amount_currency,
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
        reply_markup=await ikb.edit_offer_limit(
            user.lang_code,
            offer.limit_deals_min,
            _amount_currency,
            max_limit,
            call_msg[1],
            call_msg[2],
        ),
    )


@router.callback_query(
    F.data.startswith("EditOfferLimit_"), StateFilter(EditOfferLimit)
)
async def call_edit_limit(call: types.CallbackQuery, state: FSMContext):
    call_msg = call.data.split("_")
    async with fsm_data(state) as data:
        id_offer = data["id_offer"]
        page = data["page"]

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    new_min = parse_finite_positive_float(call_msg[1]) if len(call_msg) > 2 else None
    new_max = parse_finite_positive_float(call_msg[2]) if len(call_msg) > 2 else None
    if new_min is None or new_max is None or new_min > new_max:
        return await call.answer(
            _messages["message"][user.lang_code]["error_min_max_limit"], show_alert=True
        )

    updated = await datapro.processing_update_limit_offer(
        call.from_user.id, id_offer, new_min, new_max
    )

    if not updated:
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["success_edit_limit"],
        reply_markup=await ikb.back_to_offer(user.lang_code, id_offer, page),
    )


@router.message(StateFilter(EditOfferLimit.new_limit_deals.state))
async def advertisement_limit_orders(message: types.Message, state: FSMContext):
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

    _currency = offer.currency
    _crypto = offer.crypto

    user = await datapro.processing_select_all_info_user(message.from_user.id)

    crypto_rate = await one_crypto_rate(_crypto, _currency, datapro)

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
            "Failed to validate new limits from user %s", message.from_user.id
        )
        return await message.answer(
            _messages["message"][user.lang_code]["error_ad_limit"].format(_currency)
        )

    updated = await datapro.processing_update_limit_offer(
        message.from_user.id, id_offer, user_min_limit, user_max_limit
    )

    if not updated:
        await state.clear()
        return await message.answer(
            _messages["message"][user.lang_code]["offer_not_found"]
        )
    await message.answer(
        _messages["message"][user.lang_code]["success_edit_limit"],
        reply_markup=await ikb.back_to_offer(user.lang_code, id_offer, page),
    )
