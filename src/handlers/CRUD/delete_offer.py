from aiogram import types
from aiogram.dispatcher.filters import Text

from src.system.message_system import _messages
from loader import dp
from src.processing import data_processing as datapro
from src.handlers.keyboards import inline_keyboards as ikb
from src.handlers.user.offers import offer as main_offer


@dp.callback_query_handler(Text(startswith='offerDelete_'))
async def offer_delete(call: types.CallbackQuery):
    call_msg = call.data.split('_')

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(_messages['message'][user[8]]['delete_offer'],
                                 reply_markup = await ikb.delete_offer(user[8], int(call_msg[1]), int(call_msg[2])))


@dp.callback_query_handler(Text(startswith='offerDeleteYes_'))
async def offer_delete_yes(call: types.CallbackQuery):
    call_msg = call.data.split('_')

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    # Atomic: refunds the escrow (sell ads only) and deletes in one transaction.
    # The old code credited the full volume for every offer — including buy ads
    # that were never debited — and crashed if the offer no longer existed.
    deleted = await datapro.processing_delete_offer_with_refund(call.from_user.id, int(call_msg[1]))

    if not deleted:
        return await call.answer(_messages['message'][user[8]]['offer_not_found'], show_alert=True)

    await call.answer(_messages['message'][user[8]]['success_delete_offer'])

    await call.message.edit_text(_messages['message'][user[8]]['offers_manager'],
                                 reply_markup = await ikb.offers(user[8], datapro, call.from_user.id, int(call_msg[2])))


@dp.callback_query_handler(Text(startswith='offerDeleteNo_'))
async def offer_delete_no(call: types.CallbackQuery):
    await main_offer(call)