from aiogram import F, types

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@router.callback_query(F.data == "currency_bot")
async def setting_user(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_currency_bot"],
        reply_markup=await ikb.select_currency_bot(
            user.lang_code, user.currency, "Bot", "setting"
        ),
    )


@router.callback_query(F.data.startswith("selectCurrencyBot_"))
async def set_currency_bot(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    currency = call.data.split("_")[1]

    await datapro.processing_update_currency_bot(call.from_user.id, currency)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["setting"].format(
            user[1], user[2], currency.upper()
        ),
        reply_markup=await ikb.setting_menu(user.lang_code, currency.upper()),
    )
