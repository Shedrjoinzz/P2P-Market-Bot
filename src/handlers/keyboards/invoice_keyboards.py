"""Keyboards for the Invoices section (USD payment requests)."""

from decimal import Decimal

from aiogram.types import InlineKeyboardButton

from src.handlers.keyboards._markup import _MarkupBuilder, nav_row
from src.system.message_system import _messages


def _fmt_amount(amount) -> str:
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return format(dec.normalize(), "f")


def _toggle_state(lang_code: str, enabled) -> str:
    key = "invoice_toggle_on" if enabled else "invoice_toggle_off"
    return _messages["message"][lang_code][key]


def invoices_menu_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_create_btn"],
            callback_data="invoice_create",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_active_btn"],
            callback_data="invoice_list_1",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_pay_menu_btn"],
            callback_data="invoice_pay_menu",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="back_menu",
        )
    )
    return markup.build()


def invoice_type_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_type_once_btn"],
            callback_data="invoice_type_once",
        ),
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_type_multi_btn"],
            callback_data="invoice_type_multi",
        ),
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="invoices_menu",
        )
    )
    return markup.build()


def invoice_create_confirm_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_confirm_create_btn"],
            callback_data="invoice_confirm_create",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="invoices_menu",
        )
    )
    return markup.build()


def invoice_list_keyboard(lang_code: str, page_items, page, total_pages):
    markup = _MarkupBuilder()
    for inv in page_items:
        markup.add(
            InlineKeyboardButton(
                text=f"🟢 #{inv.id} • ${_fmt_amount(inv.amount_usd)}",
                callback_data=f"invoice_view_{inv.id}",
            )
        )
    row = nav_row(
        f"invoicePage_{page - 1}" if page > 1 else None,
        f"invoicePage_{page + 1}" if page < total_pages else None,
    )
    if row:
        markup.rows.append(row)
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="invoices_menu",
        )
    )
    return markup.build()


def invoice_owner_keyboard(lang_code: str, inv, share_url=None):
    markup = _MarkupBuilder()
    if share_url:
        markup.add(
            InlineKeyboardButton(
                text=_messages["button"][lang_code]["invoice_share_btn"],
                url=share_url,
            )
        )
    else:
        markup.add(
            InlineKeyboardButton(
                text=_messages["button"][lang_code]["invoice_share_btn"],
                callback_data=f"invoice_share_{inv.id}",
            )
        )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_qr_btn"],
            callback_data=f"invoice_qr_{inv.id}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_permissions_btn"],
            callback_data=f"invoice_perms_{inv.id}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_hidden_btn"].format(
                state=_toggle_state(lang_code, inv.hidden_message_enabled)
            ),
            callback_data=f"invoice_hidden_{inv.id}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_delete_btn"],
            callback_data=f"invoice_delete_{inv.id}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="invoice_list_1",
        )
    )
    return markup.build()


def invoice_permissions_keyboard(lang_code: str, inv):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_comments_btn"].format(
                state=_toggle_state(lang_code, inv.comments_enabled)
            ),
            callback_data=f"invoice_perm_comments_{inv.id}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_anon_btn"].format(
                state=_toggle_state(lang_code, inv.anonymous_allowed)
            ),
            callback_data=f"invoice_perm_anon_{inv.id}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data=f"invoice_view_{inv.id}",
        )
    )
    return markup.build()


def invoice_delete_confirm_keyboard(lang_code: str, invoice_id: int):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_delete_confirm_btn"],
            callback_data=f"invoice_deleteConfirm_{invoice_id}",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data=f"invoice_view_{invoice_id}",
        )
    )
    return markup.build()


def invoice_preview_keyboard(lang_code: str, inv, is_anonymous=False):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_pay_menu_btn"],
            callback_data=f"invoice_paycode_{inv.code}",
        )
    )
    if inv.anonymous_allowed:
        markup.add(
            InlineKeyboardButton(
                text=_messages["button"][lang_code]["invoice_anon_btn"].format(
                    state=_toggle_state(lang_code, is_anonymous)
                ),
                callback_data=f"invoice_anon_toggle_{inv.code}",
            )
        )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="back_menu",
        )
    )
    return markup.build()


def invoice_pay_coins_keyboard(lang_code: str, coin_options):
    """coin_options: [(coin, required_amount, balance), ...]."""
    markup = _MarkupBuilder()
    for coin, required, balance in coin_options:
        markup.add(
            InlineKeyboardButton(
                text=f"{coin} • {_fmt_amount(required)}",
                callback_data=f"invoice_coin_{coin}",
            )
        )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="invoice_pay_cancel",
        )
    )
    return markup.build()


def invoice_comment_keyboard(lang_code: str):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["skip"],
            callback_data="invoice_comment_skip",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="invoice_pay_cancel",
        )
    )
    return markup.build()


def invoice_pay_confirm_keyboard(lang_code: str, amount_coin=None, coin: str = ""):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["invoice_pay_btn"]
            .format(
                amount=_fmt_amount(amount_coin) if amount_coin is not None else "✓",
                coin=coin,
            )
            .strip(),
            callback_data="invoice_confirm_pay",
        )
    )
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="invoice_pay_cancel",
        )
    )
    return markup.build()


def invoice_back_keyboard(lang_code: str, callback_data="invoices_menu"):
    markup = _MarkupBuilder()
    markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data=callback_data,
        )
    )
    return markup.build()
