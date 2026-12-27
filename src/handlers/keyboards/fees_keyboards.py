"""Keyboards for Settings -> Fees and limits (read-only info)."""

from aiogram.types import InlineKeyboardButton

from src.handlers.keyboards._markup import _MarkupBuilder
from src.system import coin_registry
from src.system.message_system import _messages


def _button(lang_code, key, callback_data):
    return InlineKeyboardButton(
        text=_messages["button"][lang_code][key],
        callback_data=callback_data,
    )


def fees_menu_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(_button(lang_code, "wallet", "fees_wallet"))
    markup.add(_button(lang_code, "fees_p2p_btn", "fees_p2p"))
    markup.add(_button(lang_code, "back", "setting"))
    return markup.build()


def fees_wallet_coins_keyboard(lang_code: str, coins):
    markup = _MarkupBuilder()
    for coin in coins:
        markup.add(
            InlineKeyboardButton(
                text=str(coin),
                callback_data=f"fees_wallet_coin_{coin}",
            )
        )
    markup.add(_button(lang_code, "back", "fees_menu"))
    return markup.build()


def fees_networks_keyboard(lang_code: str, coin: str, networks):
    markup = _MarkupBuilder()
    for network in networks:
        markup.add(
            InlineKeyboardButton(
                text=coin_registry.withdraw_label(coin, network),
                callback_data=f"fees_wallet_net_{coin}_{network}",
            )
        )
    markup.add(_button(lang_code, "back", "fees_wallet"))
    return markup.build()


def fees_p2p_coins_keyboard(lang_code: str, coins):
    markup = _MarkupBuilder()
    for coin in coins:
        markup.add(
            InlineKeyboardButton(
                text=str(coin),
                callback_data=f"fees_p2p_coin_{coin}",
            )
        )
    markup.add(_button(lang_code, "back", "fees_menu"))
    return markup.build()


def fees_back_keyboard(lang_code: str, back_data: str):
    markup = _MarkupBuilder()
    markup.add(_button(lang_code, "back", back_data))
    return markup.build()
