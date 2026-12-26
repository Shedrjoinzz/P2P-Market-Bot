from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data == "currency_market")
async def setting_user(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    currency = await DExecute.select_user_p2p_market(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_p2p_currency"],
        reply_markup=await ikb.select_currency_bot(
            user.lang_code, currency[1], "Market", "payment_currency"
        ),
    )


@router.callback_query(F.data.startswith("selectCurrencyMarket_"))
async def set_currency_bot(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    currency = call.data.split("_")[1]

    await DExecute.update_p2p_currency(call.from_user.id, currency.upper())

    await call.message.edit_text(
        _messages["message"][user.lang_code]["p2p_currency_payment_message"],
        reply_markup=await ikb.market_payment_currency(
            user.lang_code, currency.upper()
        ),
    )
