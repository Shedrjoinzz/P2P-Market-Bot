from aiogram.types import InlineKeyboardButton

from src.handlers.keyboards._markup import _MarkupBuilder
from src.system.message_system import _messages
from src.system.timezones import short_timezone_label


async def main_menu(lang_code):
    inline_markup = _MarkupBuilder(row_width=2)
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["wallet"], callback_data="wallet"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p"], callback_data="market"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["setting"], callback_data="setting"
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["invoices"], callback_data="invoices_menu"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3, in4)
    return inline_markup.build()


# i[0].advertisement - это статус объявление (снят - публикован -> False - True)
# i[0].status - это включение торгов (выключены - включены -> False - True)


async def back_to_menu(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="deposit"
    )
    inline_markup.add(in1)
    return inline_markup.build()


async def security_menu_keyboard(lang_code, has_password=False):
    """Settings -> Security buttons.

    Password actions depend on whether a password is set; the
    require-on-withdrawal toggle only shows with a password (it
    would be meaningless without one). The blur toggle and the
    back button always show; current states are in the screen text.
    """
    inline_markup = _MarkupBuilder()
    buttons = _messages["button"][lang_code]
    if has_password:
        change_btn = InlineKeyboardButton(
            text=buttons["security_change_password_btn"],
            callback_data="security_change_password",
        )
        remove_btn = InlineKeyboardButton(
            text=buttons["security_remove_password_btn"],
            callback_data="security_remove_password",
        )
        toggle_required_btn = InlineKeyboardButton(
            text=buttons["security_toggle_required_btn"],
            callback_data="security_toggle_required",
        )
        inline_markup.add(change_btn, remove_btn)
        inline_markup.add(toggle_required_btn)
    else:
        inline_markup.add(
            InlineKeyboardButton(
                text=buttons["security_set_password_btn"],
                callback_data="security_set_password",
            )
        )
    inline_markup.add(
        InlineKeyboardButton(
            text=buttons["security_toggle_blur_btn"],
            callback_data="security_toggle_blur",
        )
    )
    inline_markup.add(
        InlineKeyboardButton(text=buttons["back"], callback_data="setting")
    )
    return inline_markup.build()


async def setting_menu(lang_code, currencu, timezone_name=None):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["referral_program"],
        callback_data="referral_program",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["bot_language"],
        callback_data="bot_language",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["currency_bot"].format(currencu),
        callback_data="currency_bot",
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["contac_us"], url="t.me/Vagif0"
    )
    in5 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="back_menu"
    )
    in_notifications = InlineKeyboardButton(
        text=_messages["button"][lang_code]["notifications_btn"],
        callback_data="notifications_menu",
    )
    in_timezone = InlineKeyboardButton(
        text=_messages["button"][lang_code]["timezone_btn"].format(
            timezone=short_timezone_label(timezone_name)
        ),
        callback_data="bot_timezone",
    )
    in_fees = InlineKeyboardButton(
        text=_messages["button"][lang_code]["fees_btn"],
        callback_data="fees_menu",
    )
    in_security = InlineKeyboardButton(
        text=_messages["button"][lang_code]["security_btn"],
        callback_data="security_menu",
    )
    inline_markup.add(in1, in_notifications, in2, in_timezone, in_fees, in_security)
    inline_markup.add(in3)
    inline_markup.add(in4)
    inline_markup.add(in5)
    return inline_markup.build()


async def back_to_setting(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="setting"
    )
    inline_markup.add(in1)
    return inline_markup.build()


async def select_language_bot(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(text="🇺🇸 English", callback_data="selectLanguageBot_en")
    in2 = InlineKeyboardButton(text="🇷🇺 Русский", callback_data="selectLanguageBot_ru")
    in4 = InlineKeyboardButton(
        text="🇺🇦 Українська", callback_data="selectLanguageBot_uk"
    )
    in5 = InlineKeyboardButton(text="🇰🇿 Қазақша", callback_data="selectLanguageBot_kk")
    in6 = InlineKeyboardButton(text="🇪🇸 Español", callback_data="selectLanguageBot_es")
    in7 = InlineKeyboardButton(
        text="🇺🇿 O'zbekcha", callback_data="selectLanguageBot_uz"
    )
    in8 = InlineKeyboardButton(
        text="🇦🇿 Azərbaycanca", callback_data="selectLanguageBot_az"
    )
    in9 = InlineKeyboardButton(text="🇹🇷 Türkçe", callback_data="selectLanguageBot_tr")
    in10 = InlineKeyboardButton(
        text="🇧🇷 Português", callback_data="selectLanguageBot_pt"
    )
    in11 = InlineKeyboardButton(
        text="🇮🇩 Bahasa Indonesia", callback_data="selectLanguageBot_id"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="setting"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in4, in5)
    inline_markup.add(in6, in7)
    inline_markup.add(in8, in9)
    inline_markup.add(in10, in11)
    inline_markup.add(in3)
    return inline_markup.build()


async def select_currency_bot(lang_code, currency, _local, _call):
    rub = "RUB"
    usd = "USD"

    if currency.upper() == rub:
        rub = "• RUB •"
    if currency.upper() == usd:
        usd = "• USD •"

    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(text=rub, callback_data=f"selectCurrency{_local}_rub")
    in2 = InlineKeyboardButton(text=usd, callback_data=f"selectCurrency{_local}_usd")
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data=_call
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    return inline_markup.build()


_ONBOARDING_LANGUAGES = [
    ("en", "🇺🇸 English"),
    ("ru", "🇷🇺 Русский"),
    ("uk", "🇺🇦 Українська"),
    ("kk", "🇰🇿 Қазақша"),
    ("es", "🇪🇸 Español"),
    ("uz", "🇺🇿 O'zbekcha"),
    ("az", "🇦🇿 Azərbaycanca"),
    ("tr", "🇹🇷 Türkçe"),
    ("pt", "🇧🇷 Português"),
    ("id", "🇮🇩 Bahasa Indonesia"),
]


def onboarding_language_keyboard(detected_lang_code):
    inline_markup = _MarkupBuilder(row_width=2)
    for code, name in _ONBOARDING_LANGUAGES:
        text = f"• {name} •" if code == detected_lang_code else name
        inline_markup.add(
            InlineKeyboardButton(text=text, callback_data=f"onb_lang_{code}")
        )
    return inline_markup.build()


def onboarding_terms_keyboard(lang_code):
    inline_markup = _MarkupBuilder()
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["onboarding_accept_btn"],
            callback_data="onb_terms_accept",
        )
    )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["onboarding_decline_btn"],
            callback_data="onb_terms_decline",
        )
    )
    return inline_markup.build()
