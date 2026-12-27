"""Keyboard for Settings -> Time zone (paginated IANA list)."""

from aiogram.types import InlineKeyboardButton

from src.handlers.keyboards._markup import _MarkupBuilder, nav_row, paginate
from src.system.message_system import _messages
from src.system.timezones import (
    TIMEZONE_OPTIONS,
    TIMEZONES_PER_PAGE,
    normalize_timezone,
    timezone_label,
)


def timezone_keyboard(lang_code: str, current_timezone, page: int = 1):
    current = normalize_timezone(current_timezone)
    indexed = list(enumerate(TIMEZONE_OPTIONS))
    page_items, page, total_pages = paginate(
        indexed, page=page, per_page=TIMEZONES_PER_PAGE
    )

    markup = _MarkupBuilder()
    for index, name in page_items:
        label = timezone_label(name)
        if name == current:
            label = f"• {label} •"
        markup.add(
            InlineKeyboardButton(
                text=label,
                callback_data=f"tzsel_{index}",
            )
        )

    if total_pages > 1:
        markup.rows.append(
            nav_row(
                prev_data=f"tzpage_{page - 1}" if page > 1 else None,
                next_data=f"tzpage_{page + 1}" if page < total_pages else None,
            )
        )

    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="setting",
        )
    )
    return markup.build()
