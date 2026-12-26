from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data == "payment_currency")
async def p2p_payment_currency(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    currency_market = await DExecute.select_user_p2p_market(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["p2p_currency_payment_message"],
        reply_markup=await ikb.market_payment_currency(
            user.lang_code, currency_market[1]
        ),
    )
