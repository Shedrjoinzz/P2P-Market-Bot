import logging

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text

from loader import dp
from src.filters.filter import filter_decimal
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.states.state import (
    EditOfferLimit,
    EditOfferPayment,
    EditOfferPrice,
    EditOfferTime,
    EditOfferVolume,
)
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


@dp.callback_query_handler(Text(startswith="myOffersPage_"))
async def my_offers(call: types.CallbackQuery):
    page = int(call.data.split("_")[1])
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["offers_manager"],
        reply_markup=await ikb.offers(user.lang_code, datapro, call.from_user.id, page),
    )


@dp.callback_query_handler(
    Text(startswith="BackFromEditOffer_"),
    state=[
        EditOfferPrice,
        EditOfferVolume,
        EditOfferLimit,
        EditOfferPayment,
        EditOfferTime,
    ],
)
@dp.callback_query_handler(Text(startswith="EditOfferSave_"), state=EditOfferPrice)
@dp.callback_query_handler(Text(startswith="openOfferEdit_"))
async def open_offer_edit(call: types.CallbackQuery, state: FSMContext):
    await state.finish()
    await offer(call)


async def offer(call: types.CallbackQuery):
    call_status_offer = call.data.split("_")

    id_offer = int(call.data.split("_")[1])

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    offer = await datapro.processing_select_offer(id_offer, call.from_user.id)

    if offer is None:
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    label_pay = ""

    for index, payments in enumerate(offer.payment_method.split(",")):
        if not payments.strip():
            continue
        try:
            payment = await datapro.processing_select_payment_info(
                call.from_user.id, int(payments)
            )
        except ValueError:
            continue
        if payment is None:
            continue
        label_pay += f"{index+1}) {payment[3]} *{payment[4][-4:]}\n"

    key_method_time = "time_min"
    if offer.amount_time == 1:
        key_method_time = "time_hour"
    label_time = _messages["button"][user.lang_code][key_method_time].format(
        offer.amount_time
    )

    status_offer = offer.advertisement

    json_key_method_active = "active_ad"

    page = call_status_offer[2]

    if len(call_status_offer) > 3:
        page = call_status_offer[3]
        if call_status_offer[2] == "True":
            status_offer = False

        if call_status_offer[2] == "False":
            status_offer = True

        await datapro.processing_update_status_offer(
            call.from_user.id, offer.id, status_offer
        )

    if status_offer == False:
        json_key_method_active = "deactive_ad"

    label_isActive_advertisement = _messages["message"][user.lang_code][
        json_key_method_active
    ]

    try:
        valume = await filter_decimal(offer.count)
    except ValueError:
        valume = str(offer.count)

    type_add_message = _messages["button"][user.lang_code][offer.type_add]

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["offer_info"].format(
                offer.id,
                offer.id,
                type_add_message,
                offer.crypto,
                offer.currency,
                offer.crypto_rates,
                offer.currency,
                valume,
                offer.crypto,
                offer.limit_deals_min,
                offer.currency,
                offer.limit_deals_max,
                offer.currency,
                label_pay,
                label_time,
                label_isActive_advertisement,
            ),
            reply_markup=await ikb.view_offer(
                user.lang_code, status_offer, offer.id, page
            ),
        )
    except Exception:
        logger.debug("Could not update offer message", exc_info=True)
