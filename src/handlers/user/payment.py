from aiogram import types
from aiogram.dispatcher.filters import Text

from loader import dp
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@dp.callback_query_handler(text="payment_method")
async def payment_method(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["p2p_payment"],
        reply_markup=await ikb.select_all_payment_user(
            user.lang_code, datapro, call.from_user.id
        ),
    )


@dp.callback_query_handler(Text(startswith="givePayment_"))
async def call_give_payment(call: types.CallbackQuery):
    _id_payment = call.data.split("_")[1]

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    payment_info = await datapro.processing_select_payment_info(
        call.from_user.id, int(_id_payment)
    )

    if payment_info is None:
        return await call.answer(
            _messages["message"][user.lang_code]["payment_not_found"], show_alert=True
        )

    title = payment_info.payment_title
    if title is None:
        title = _messages["message"][user.lang_code]["not_specific_title_payment"]

    await call.message.edit_text(
        _messages["message"][user.lang_code]["payment_info"].format(
            title,
            payment_info.payment_type,
            payment_info.payment_currency,
            payment_info.payment_method,
            payment_info.payment_data,
        ),
        reply_markup=await ikb.menu_payment_nav(user.lang_code, _id_payment),
    )
