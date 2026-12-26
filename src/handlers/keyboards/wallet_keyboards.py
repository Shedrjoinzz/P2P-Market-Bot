from aiogram.types import InlineKeyboardButton

from src.database.dbase import DExecute
from src.handlers.keyboards._markup import _MarkupBuilder
from src.system import coin_registry
from src.system.message_system import _messages


def withdraw_network_label(coin: str, network: str) -> str:
    return coin_registry.withdraw_label(coin, network)


def withdraw_coins_keyboard(lang_code: str):
    builder = _MarkupBuilder()
    for coin in coin_registry.WITHDRAW_COINS:
        builder.add(
            InlineKeyboardButton(text=coin, callback_data=f"withdraw_coin_{coin}")
        )
    return builder.build()


def withdraw_networks_keyboard(coin: str, lang_code: str):
    builder = _MarkupBuilder()
    for network in coin_registry.withdraw_networks(coin):
        builder.add(
            InlineKeyboardButton(
                text=withdraw_network_label(coin, network),
                callback_data=f"withdraw_net_{coin}_{network}",
            )
        )
    return builder.build()


async def crypto_deposit(lang_code):
    inline_markup = _MarkupBuilder()
    for cryptocurrency in await DExecute.select_listing_crypto():
        in1 = InlineKeyboardButton(
            text=str(cryptocurrency), callback_data=f"deposit_{cryptocurrency}"
        )
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="back_menu"
    )
    inline_markup.add(in2)
    return inline_markup.build()


def deposit_network_label(coin: str, network: str) -> str:
    """Human label for a deposit route, e.g. USDT on Ethereum."""
    return coin_registry.deposit_label(coin, network)


async def select_deposit_network(lang_code, coin, networks):
    """Network picker for coins depositable on several chains."""
    inline_markup = _MarkupBuilder()
    for network in networks:
        inline_markup.add(
            InlineKeyboardButton(
                text=deposit_network_label(coin, network),
                callback_data=f"depositNet_{coin}_{network}",
            )
        )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="deposit"
        )
    )
    return inline_markup.build()


async def selection_wallet(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["deposit"], callback_data="deposit"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["withdraw"], callback_data="withdraw_"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="back_menu"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def selection_network(lang_code, network: list):
    inline_markup = _MarkupBuilder()
    for net in network:
        in1 = InlineKeyboardButton(text=net, callback_data=f"network_{net}")
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="deposit_"
    )
    inline_markup.add(in2)
    return inline_markup.build()
