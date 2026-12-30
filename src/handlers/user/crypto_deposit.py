from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system import wallet_hd
from src.system.message_system import _messages


def _network_words(coin: str, network: str) -> tuple[str, str]:
    """(display label, short name) for the deposit screen.

    The headline shows the standard (``TRON – TRC20``), while the
    warning underneath names only the chain (``TRON``).
    """
    label = ikb.deposit_network_label(coin, network)
    display = label.replace(" (ERC-20)", " – ERC20").replace(" (TRC-20)", " – TRC20")
    short = display.split(" – ")[0].split(" (")[0]
    return display, short


async def _show_deposit_address(
    call: types.CallbackQuery, user, coin: str, network: str
):
    address = await DExecute.get_deposit_address(call.from_user.id, coin, network)
    if address:
        network_label, network_short = _network_words(coin, network)
        text = _messages["message"][user.lang_code]["deposit_onchain_address"].format(
            coin=coin,
            network=network_short,
            network_label=network_label,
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
    # Answer first: Telegram spins the button until callback.answer(),
    # however long the DB lookup / edit below takes.
    await call.answer()
    user = await DExecute.select_user_all_info(call.from_user.id)

    coin = call.data.split("_")[1]
    networks = wallet_hd.enabled_deposit_networks(coin)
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
    await call.answer()
    user = await DExecute.select_user_all_info(call.from_user.id)

    _prefix, coin, network = call.data.split("_")
    if network in wallet_hd.enabled_deposit_networks(coin):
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
    await call.answer()
    user = await DExecute.select_user_all_info(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["selection_deposit_message"],
        reply_markup=await ikb.crypto_deposit(lang_code=user.lang_code),
    )
