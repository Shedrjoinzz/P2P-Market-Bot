from aiogram import F, types

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@router.callback_query(F.data.startswith("deposit_"))
async def selection_deposit(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    call_message = call.data.split("_")
    await call.message.edit_text(
        _messages["message"][user.lang_code]["war_deposit_crypto"].format(
            call_message[1]
        ),
        reply_markup=await ikb.back_to_menu(user.lang_code),
    )


@router.callback_query(F.data == "deposit")
async def deposit(call: types.CallbackQuery):
    # Ban enforcement lives in ThrottlingMiddleware (anti_spam): banned
    # users are cancelled before this handler runs.
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["selection_deposit_message"],
        reply_markup=await ikb.crypto_deposit(
            lang_code=user.lang_code, datapro=datapro
        ),
    )
