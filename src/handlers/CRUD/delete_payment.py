from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data.startswith("deletePayment_"))
async def call_edit_payment(call: types.CallbackQuery):
    _id_payment = call.data.split("_")[1]

    user = await DExecute.select_user_all_info(call.from_user.id)

    if await DExecute.select_payment_info(call.from_user.id, int(_id_payment)) is None:
        return await call.answer(
            _messages["message"][user.lang_code]["payment_not_found"], show_alert=True
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_delete_payment"],
        reply_markup=await ikb.is_delete_payment(user.lang_code, _id_payment),
    )


@router.callback_query(F.data.startswith("yesDelete_"))
async def yes_delete(call: types.CallbackQuery):
    _id_payment = call.data.split("_")[1]

    user = await DExecute.select_user_all_info(call.from_user.id)
    deleted = await DExecute.delete_payment(call.from_user.id, int(_id_payment))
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
            user.lang_code, call.from_user.id
        ),
    )
