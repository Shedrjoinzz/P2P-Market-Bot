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


def p2p_username_prompt_keyboard(lang_code: str):
    """Set-username screen: dice button for a fresh random name + back."""
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["profile_random_username_btn"],
            callback_data="profile_random_username",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="p2p_profile",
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


def public_profile_keyboard(
    lang_code: str,
    profile_id: int,
    period: str,
    offer_id,
    reviews_total: int,
    reviews_percent: int,
    active_ads: int,
    is_blocked: bool,
    is_self: bool,
):
    """Public profile (opened from an ad's seller link): period toggle,
    ads count, reviews, block/unblock and back to the ad when known."""
    buttons = _messages["button"][lang_code]
    offer_part = offer_id or 0
    markup = _MarkupBuilder(row_width=2)
    markup.add(
        InlineKeyboardButton(
            text=_period_label(lang_code, "profile_period_30_btn", period == PERIOD_30),
            callback_data=f"pubProfilePeriod_{PERIOD_30}_{profile_id}_{offer_part}",
        ),
        InlineKeyboardButton(
            text=_period_label(
                lang_code, "profile_period_all_btn", period == PERIOD_ALL
            ),
            callback_data=f"pubProfilePeriod_{PERIOD_ALL}_{profile_id}_{offer_part}",
        ),
    )
    markup.row_width = 1
    if active_ads > 0:
        ads_text = buttons["public_profile_ads_btn"].format(count=active_ads)
    else:
        ads_text = buttons["public_profile_no_ads_btn"]
    markup.add(
        InlineKeyboardButton(text=ads_text, callback_data=f"pubProfileAds_{profile_id}")
    )
    markup.add(
        InlineKeyboardButton(
            text=buttons["offer_reviews"].format(
                total=reviews_total, percent=reviews_percent
            ),
            callback_data=f"pubProfileReviews_{profile_id}",
        )
    )
    if not is_self:
        block_key = "pub_profile_unblock_btn" if is_blocked else "pub_profile_block_btn"
        markup.add(
            InlineKeyboardButton(
                text=buttons[block_key],
                callback_data=(f"pubProfileBlock_{profile_id}_{offer_part}_{period}"),
            )
        )
    if offer_id:
        back_text = buttons["back_to_offer"]
        back_data = f"viewOffer_{offer_id}"
    else:
        back_text = buttons["back"]
        back_data = "market"
    markup.add(InlineKeyboardButton(text=back_text, callback_data=back_data))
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
