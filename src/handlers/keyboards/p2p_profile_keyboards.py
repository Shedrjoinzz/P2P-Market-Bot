"""Keyboards for P2P Market -> My profile."""

from aiogram.types import InlineKeyboardButton

from src.handlers.keyboards._markup import _MarkupBuilder
from src.system.message_system import _messages

PERIOD_30 = "30"
PERIOD_ALL = "all"


def _period_label(lang_code, key, active):
    label = _messages["button"][lang_code][key]
    return f"• {label} •" if active else label


def p2p_profile_keyboard(lang_code: str, period: str, positive: int, percent: int):
    buttons = _messages["button"][lang_code]
    markup = _MarkupBuilder(row_width=2)
    markup.add(
        InlineKeyboardButton(
            text=_period_label(lang_code, "profile_period_30_btn", period == PERIOD_30),
            callback_data="profile_period_30",
        ),
        InlineKeyboardButton(
            text=_period_label(
                lang_code, "profile_period_all_btn", period == PERIOD_ALL
            ),
            callback_data="profile_period_all",
        ),
    )
    markup.row_width = 1
    markup.add(
        InlineKeyboardButton(
            text=buttons["profile_my_ads_btn"],
            callback_data="myOffersPage_1",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=buttons["profile_set_username_btn"],
            callback_data="profile_set_username",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=buttons["profile_blacklist_btn"],
            callback_data="profile_blacklist",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=buttons["profile_reviews_btn"].format(
                positive=positive, percent=percent
            ),
            callback_data="profile_reviews",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=buttons["profile_back_market_btn"],
            callback_data="market",
        )
    )
    return markup.build()


def p2p_profile_back_keyboard(lang_code: str, back_data: str = "p2p_profile"):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data=back_data,
        )
    )
    return markup.build()


def p2p_blacklist_keyboard(lang_code: str, entries):
    """entries: [(blocked_id, display_label)] in list order."""
    buttons = _messages["button"][lang_code]
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=buttons["profile_blacklist_add_btn"],
            callback_data="profile_blacklist_add",
        )
    )
    for blocked_id, label in entries:
        markup.add(
            InlineKeyboardButton(
                text=f"{label} ✖",
                callback_data=f"profile_unblock_{blocked_id}",
            )
        )
    markup.add(
        InlineKeyboardButton(
            text=buttons["back"],
            callback_data="p2p_profile",
        )
    )
    return markup.build()
