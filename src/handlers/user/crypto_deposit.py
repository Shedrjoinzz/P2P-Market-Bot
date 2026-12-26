from aiogram import F, types

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@router.callback_query(F.data.startswith("deposit_"))
async def selection_deposit(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    call_message = call.data.split("_")
    coin = call_message[1]
    address = await datapro.processing_get_deposit_address(call.from_user.id, coin)
    if address:
        network = "TRON (TRC-20)" if coin == "USDT" else "Bitcoin"
        text = _messages["message"][user.lang_code]["deposit_onchain_address"].format(
            coin=coin, network=network, address=address
        )
    else:
        text = _messages["message"][user.lang_code]["war_deposit_crypto"].format(coin)
    await call.message.edit_text(
        text,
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
