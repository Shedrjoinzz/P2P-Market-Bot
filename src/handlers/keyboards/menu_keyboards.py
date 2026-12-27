from aiogram.types import InlineKeyboardButton

from src.handlers.keyboards._markup import _MarkupBuilder
from src.system.message_system import _messages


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
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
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


async def setting_menu(lang_code, currencu):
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
    inline_markup.add(in1, in2)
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
