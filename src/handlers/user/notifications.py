"""Settings -> Notifications module.

Hub (general mailings / referrals) -> category list -> one detail
screen per category with two toggles: notifications on/off and sound
on/off. Preferences persist per user (see
``NotificationSettingsRepo``); sound off is delivered silently by the
covered senders via Telegram's ``disable_notification``.
"""

import logging

from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.database.notification_settings_repo import (
    NOTIFICATION_CATEGORIES,
    NOTIFICATION_MARKETING,
    NOTIFICATION_NEWS,
    NOTIFICATION_REFERRAL_REWARDS,
)
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

_CATEGORY_BUTTON_KEY = {
    NOTIFICATION_NEWS: "notification_news_btn",
    NOTIFICATION_MARKETING: "notification_marketing_btn",
    NOTIFICATION_REFERRAL_REWARDS: "notification_referral_rewards_btn",
}


async def _lang_code(user_id, fallback=None) -> str:
    user = await DExecute.select_user_all_info(user_id)
    if user is not None and user.lang_code in _messages["message"]:
        return user.lang_code
    return normalize_lang_code(fallback)


def _text(key, lang_code, **fmt) -> str:
    return _messages["message"][lang_code][key].format(**fmt)


def _category_name(lang_code, category) -> str:
    return _messages["button"][lang_code][_CATEGORY_BUTTON_KEY[category]]


def _category_values(settings, category):
    if category == NOTIFICATION_NEWS:
        return settings.news_enabled, settings.news_sound
    if category == NOTIFICATION_MARKETING:
        return settings.marketing_enabled, settings.marketing_sound
    return settings.referral_rewards_enabled, settings.referral_rewards_sound


async def _show_detail(call, lang_code, category, settings=None):
    if settings is None:
        settings = await DExecute.get_notification_settings(call.from_user.id)
    enabled, sound_enabled = _category_values(settings, category)
    await call.message.edit_text(
        _text(
            "notification_detail_title",
            lang_code,
            name=_category_name(lang_code, category),
        ),
        reply_markup=ikb.notification_detail_keyboard(
            lang_code, category, enabled, sound_enabled
        ),
    )


@router.callback_query(F.data == "notifications_menu")
async def notifications_menu(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await call.message.edit_text(
        _text("notifications_title", lang_code),
        reply_markup=ikb.notifications_menu_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data == "notif_general")
async def notifications_general(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await call.message.edit_text(
        _text("notifications_general_title", lang_code),
        reply_markup=ikb.notifications_general_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data == "notif_referrals")
async def notifications_referrals(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await call.message.edit_text(
        _text("notifications_referrals_title", lang_code),
        reply_markup=ikb.notifications_referrals_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data.startswith("notif_open_"))
async def notification_open(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    category = call.data[len("notif_open_") :]
    if category not in NOTIFICATION_CATEGORIES:
        await call.answer()
        return
    await _show_detail(call, lang_code, category)
    await call.answer()


@router.callback_query(F.data.startswith("notif_enabled_"))
async def notification_enabled_toggle(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    category = call.data[len("notif_enabled_") :]
    if category not in NOTIFICATION_CATEGORIES:
        await call.answer()
        return
    settings = await DExecute.get_notification_settings(call.from_user.id)
    enabled, _sound = _category_values(settings, category)
    updated = await DExecute.set_notification_setting(
        call.from_user.id, category, enabled=not enabled
    )
    if updated is None:
        await call.answer()
        return
    await _show_detail(call, lang_code, category, settings=updated)
    await call.answer()


@router.callback_query(F.data.startswith("notif_sound_"))
async def notification_sound_toggle(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    category = call.data[len("notif_sound_") :]
    if category not in NOTIFICATION_CATEGORIES:
        await call.answer()
        return
    settings = await DExecute.get_notification_settings(call.from_user.id)
    _enabled, sound_enabled = _category_values(settings, category)
    updated = await DExecute.set_notification_setting(
        call.from_user.id, category, sound=not sound_enabled
    )
    if updated is None:
        await call.answer()
        return
    await _show_detail(call, lang_code, category, settings=updated)
    await call.answer()
