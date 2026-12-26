from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data == "payment_currency")
async def p2p_payment_currency(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    currency_market = await DExecute.select_user_p2p_market(call.from_user.id)

    if currency_market is None:
        # No market-settings row yet (user opened this from the wallet
        # without visiting Market): create it with the profile currency,
        # mirroring handlers/user/market.py.
        await DExecute.add_user_p2p_market(
            call.from_user.id, True, user.currency.upper()
        )
        current_currency = user.currency.upper()
    else:
        current_currency = currency_market[1]

    await call.message.edit_text(
        _messages["message"][user.lang_code]["p2p_currency_payment_message"],
        reply_markup=await ikb.market_payment_currency(
            user.lang_code, current_currency
        ),
    )
