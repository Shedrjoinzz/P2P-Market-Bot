from aiogram import types
from aiogram.dispatcher.filters import Text

from loader import dp
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@dp.callback_query_handler(Text(startswith="deletePayment_"))
async def call_edit_payment(call: types.CallbackQuery):
    _id_payment = call.data.split("_")[1]

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    if (
        await datapro.processing_select_payment_info(
            call.from_user.id, int(_id_payment)
        )
        is None
    ):
        return await call.answer(
            _messages["message"][user.lang_code]["payment_not_found"], show_alert=True
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_delete_payment"],
        reply_markup=await ikb.is_delete_payment(user.lang_code, _id_payment),
    )


@dp.callback_query_handler(Text(startswith="yesDelete_"))
async def yes_delete(call: types.CallbackQuery):
    _id_payment = call.data.split("_")[1]

    user = await datapro.processing_select_all_info_user(call.from_user.id)
    deleted = await datapro.processing_delete_payment(
        call.from_user.id, int(_id_payment)
    )
    if not deleted:
        return await call.answer(
            _messages["message"][user.lang_code]["payment_in_use_deal"],
            show_alert=True,
        )

    await call.answer(
        _messages["message"][user.lang_code]["alert_success_delete_payment"],
        show_alert=False,
    )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["p2p_payment"],
        reply_markup=await ikb.select_all_payment_user(
            user.lang_code, datapro, call.from_user.id
        ),
    )
