"""Keyboards for Settings -> Notifications."""

from aiogram.types import InlineKeyboardButton

from src.database.notification_settings_repo import (
    NOTIFICATION_MARKETING,
    NOTIFICATION_NEWS,
    NOTIFICATION_REFERRAL_REWARDS,
)
from src.handlers.keyboards._markup import _MarkupBuilder
from src.system.message_system import _messages

_CATEGORY_PARENT = {
    NOTIFICATION_NEWS: "notif_general",
    NOTIFICATION_MARKETING: "notif_general",
    NOTIFICATION_REFERRAL_REWARDS: "notif_referrals",
}


def _state(lang_code: str, enabled) -> str:
    key = "notification_state_on" if enabled else "notification_state_off"
    return _messages["message"][lang_code][key]


def notifications_menu_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["notifications_general_btn"],
            callback_data="notif_general",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["notifications_referrals_btn"],
            callback_data="notif_referrals",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="setting",
        )
    )
    return markup.build()


def notifications_general_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["notification_news_btn"],
            callback_data=f"notif_open_{NOTIFICATION_NEWS}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["notification_marketing_btn"],
            callback_data=f"notif_open_{NOTIFICATION_MARKETING}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="notifications_menu",
        )
    )
    return markup.build()


def notifications_referrals_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["notification_referral_rewards_btn"],
            callback_data=f"notif_open_{NOTIFICATION_REFERRAL_REWARDS}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="notifications_menu",
        )
    )
    return markup.build()


def notification_detail_keyboard(lang_code: str, category: str, enabled, sound_enabled):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["notification_enabled_btn"].format(
                state=_state(lang_code, enabled)
            ),
            callback_data=f"notif_enabled_{category}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["notification_sound_btn"].format(
                state=_state(lang_code, sound_enabled)
            ),
            callback_data=f"notif_sound_{category}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data=_CATEGORY_PARENT.get(category, "notifications_menu"),
        )
    )
    return markup.build()
