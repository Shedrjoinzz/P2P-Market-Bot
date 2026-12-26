from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data == "payment_method")
async def payment_method(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["p2p_payment"],
        reply_markup=await ikb.select_all_payment_user(
            user.lang_code, call.from_user.id
        ),
    )


@router.callback_query(F.data.startswith("givePayment_"))
async def call_give_payment(call: types.CallbackQuery):
    _id_payment = call.data.split("_")[1]

    user = await DExecute.select_user_all_info(call.from_user.id)

    payment_info = await DExecute.select_payment_info(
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
