from aiogram import F, types

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


async def _show_deposit_address(
    call: types.CallbackQuery, user, coin: str, network: str
):
    address = await datapro.processing_get_deposit_address(
        call.from_user.id, coin, network
    )
    if address:
        text = _messages["message"][user.lang_code]["deposit_onchain_address"].format(
            coin=coin,
            network=ikb.deposit_network_label(coin, network),
            address=address,
        )
    else:
        text = _messages["message"][user.lang_code]["war_deposit_crypto"].format(coin)
    await call.message.edit_text(
        text,
        reply_markup=await ikb.back_to_menu(user.lang_code),
    )


@router.callback_query(F.data.startswith("deposit_"))
async def selection_deposit(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    coin = call.data.split("_")[1]
    networks = datapro.processing_deposit_networks(coin)
    if len(networks) > 1:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["deposit_select_network"].format(
                coin=coin
            ),
            reply_markup=await ikb.select_deposit_network(
                user.lang_code, coin, networks
            ),
        )
        return
    if len(networks) == 1:
        await _show_deposit_address(call, user, coin, networks[0])
        return
    text = _messages["message"][user.lang_code]["war_deposit_crypto"].format(coin)
    await call.message.edit_text(
        text,
        reply_markup=await ikb.back_to_menu(user.lang_code),
    )


@router.callback_query(F.data.startswith("depositNet_"))
async def selection_deposit_network(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    _prefix, coin, network = call.data.split("_")
    if network in datapro.processing_deposit_networks(coin):
        await _show_deposit_address(call, user, coin, network)
        return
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
