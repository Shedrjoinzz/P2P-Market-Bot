import logging

from aiogram import exceptions, types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text

from loader import dp
from src.handlers.keyboards import inline_keyboards as ikb
from src.handlers.user.offers import offer as main_offer
from src.processing import data_processing as datapro
from src.states.state import EditOfferTime
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


@dp.callback_query_handler(Text(startswith="offerEditPaymentTime_"))
async def offer_edit_payment_time(call: types.CallbackQuery, state: FSMContext):
    call_msg = call.data.split("_")

    await state.set_state(EditOfferTime.new_time.state)

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    offer = await datapro.processing_select_offer(int(call_msg[1]), call.from_user.id)

    if offer is None:
        await state.finish()
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    async with state.proxy() as data:
        data["id_offer"] = int(call_msg[1])
        data["new_time"] = offer.amount_time
        data["page"] = int(call_msg[2])

    _time = f"newTimerDeals_{offer.amount_time}"

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_time_deals"],
        reply_markup=await ikb.edit_offer_time(
            user.lang_code, _time, int(call_msg[1]), int(call_msg[2])
        ),
    )


@dp.callback_query_handler(
    Text(startswith="newTimerDeals_"), state=EditOfferTime.new_time.state
)
async def set_new_timer_deals(call: types.CallbackQuery, state: FSMContext):
    call_msg = call.data.split("_")

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    try:
        new_time = int(call_msg[1])
    except (ValueError, IndexError):
        return await call.answer(
            _messages["message"][user.lang_code]["error_invalid_value"], show_alert=True
        )
    if new_time <= 0:
        return await call.answer(
            _messages["message"][user.lang_code]["error_invalid_value"], show_alert=True
        )

    async with state.proxy() as data:
        id_offer = data["id_offer"]
        data["new_time"] = new_time
        page = data["page"]

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_time_deals"],
            reply_markup=await ikb.edit_offer_time(
                user.lang_code, call.data, id_offer, page
            ),
        )
    except exceptions.MessageNotModified:
        logger.debug("Timer selection message not modified")


@dp.callback_query_handler(
    Text(startswith="saveEditOfferTime_"), state=EditOfferTime.new_time.state
)
async def save_edit_offer_time(call: types.CallbackQuery, state: FSMContext):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    async with state.proxy() as data:
        id_offer = data["id_offer"]
        new_time = data["new_time"]

    updated = await datapro.processing_update_time_offer(
        call.from_user.id, id_offer, new_time
    )

    await state.finish()

    if not updated:
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    await call.answer(
        _messages["message"][user.lang_code]["success_edit_payment"], show_alert=False
    )

    await main_offer(call)
