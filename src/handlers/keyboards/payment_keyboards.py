from decimal import Decimal

from aiogram.types import InlineKeyboardButton

from src.database.dbase import DExecute
from src.handlers.keyboards._markup import _MarkupBuilder, nav_row, paginate
from src.system.message_system import _messages


def _fmt_price(value) -> str:
    """Grouped price for payment-method buttons (see market keyboards):
    decimals are preserved (64.4077 stays 64.4077), thousands grouped."""
    if value is None:
        return "—"
    dec = Decimal(str(value))
    if dec == 0:
        return "0"
    text = format(dec.normalize(), "f")
    sign = ""
    if text.startswith("-"):
        sign, text = "-", text[1:]
    int_part, dot, frac_part = text.partition(".")
    if int_part.isdigit() and len(int_part) > 3:
        int_part = f"{int(int_part):,}".replace(",", " ")
    return f"{sign}{int_part}{dot}{frac_part}"


def _price_with_currency(value, currency) -> str:
    formatted = _fmt_price(value)
    if currency == "USD":
        return f"${formatted}"
    if currency == "RUB":
        return f"{formatted}₽"
    return f"{formatted} {currency}" if currency else formatted


async def select_payments_admin(lang_code, currency):
    inline_markup = _MarkupBuilder()
    payments = await DExecute.select_payments()
    for payment in payments:
        pay = ""
        _type = ""

        if lang_code == "ru":
            pay = payment[0].name.split("_")[1]
            _type = payment[0].type.split("_")[1]

        if lang_code == "en":
            pay = payment[0].name.split("_")[0]
            _type = payment[0].type.split("_")[0]

        if lang_code != "ru" and lang_code != "en":
            pay = payment[0].name.split("_")[0]
            _type = payment[0].type.split("_")[0]

        if currency in payment[0].currency:
            in1 = InlineKeyboardButton(
                text=f"{pay}", callback_data=f"addPaymentsAdmin_{pay}_{_type}"
            )
            inline_markup.add(in1)

    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="cancel_add_payment_method",
    )
    inline_markup.add(in2)
    return inline_markup.build()


async def select_all_payment_user(lang_code, id_user):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["add_new_payment"],
        callback_data="add_payment_method",
    )
    inline_markup.add(in1)

    numeb = await DExecute.select_payments_method(id_user, _all=False)

    for i in numeb:
        account_number = "*" + i[0].payment_data[-4:]
        if not i[0].payment_title is None:
            account_number = "• " + i[0].payment_title

        in2 = InlineKeyboardButton(
            text=f"{i[0].payment_method} {account_number}",
            callback_data=f"givePayment_{i[0].id}",
        )
        inline_markup.add(in2)

    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="payment_currency"
    )
    inline_markup.add(in3)
    return inline_markup.build()


async def state_add_payments_back(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="cancel_add_payment_method",
    )
    inline_markup.add(in1)
    return inline_markup.build()


async def skip_add_title_payments(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["skip"], callback_data="skip"
    )
    inline_markup.add(in1)
    return inline_markup.build()


async def menu_payment_nav(lang_code, _id):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["edit_title_payment"],
        callback_data=f"editPayment_{_id}",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["delete_payment"],
        callback_data=f"deletePayment_{_id}",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data=f"payment_method"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def cancel_edit_payment(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="cancel_edit_payment",
    )
    inline_markup.add(in1)
    return inline_markup.build()


async def is_delete_payment(lang_code, _id):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["yes"], callback_data=f"yesDelete_{_id}"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["no"], callback_data=f"givePayment_{_id}"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data=f"givePayment_{_id}"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def select_advertisement_payment(lang_code, id_user, payment_id, currency):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["add_new_payment"],
        callback_data="add_payment_method_state",
    )
    inline_markup.add(in1)

    numeb = await DExecute.select_payments_method(id_user, _all=False)

    for i in numeb:
        if i[0].payment_currency == currency:
            account_number = "*" + i[0].payment_data[-4:]
            if not i[0].payment_title is None:
                account_number = "- " + i[0].payment_title

            in2 = InlineKeyboardButton(
                text=f"{i[0].payment_method} {account_number}",
                callback_data=f"advertisementPayment_{i[0].id}",
            )
            for pay_id in payment_id:
                if in2.callback_data == f"advertisementPayment_{pay_id}":
                    in2.text = f"• {in2.text} •"
                else:
                    in2.text = f"{in2.text}"

            inline_markup.add(in2)

    if payment_id != [] and payment_id != "none":
        in3 = InlineKeyboardButton(
            text=_messages["button"][lang_code]["continue"],
            callback_data="continue_advertisement",
        )
        inline_markup.add(in3)

    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_markup.add(in4)
    return inline_markup.build()


async def select_sell_payment_method_type(
    lang_code, type_p2p_char, call_prev_data, side="sell", page=1
):
    inline_markup = _MarkupBuilder()
    pay = await DExecute.select_payments()

    _index = 0
    if lang_code == "ru":
        _index = 1

    matched = [i for i in pay if type_p2p_char in i[0].currency]

    # Best rate + live offer count per method for this coin/side, so the
    # button reads like "Sberbank • 64.3₽ • 5" instead of a bare name.
    stats_ok = True
    try:
        stats = await DExecute.select_payment_method_stats(
            call_prev_data,
            type_p2p_char,
            "sell" if side == "buy" else "buy",
        )
    except Exception:
        stats = {}
        stats_ok = False

    page_items, page, total_pages = paginate(matched, page)
    for i in page_items:
        name = i[0].name.split("_")[_index]
        best, count = stats.get(i[0].id, (None, 0))
        if best is not None:
            text = f"{name} • {_price_with_currency(best, type_p2p_char)} • {count}"
        elif stats_ok:
            # No live offers for this method: say so on the button
            # instead of inviting a tap into an empty list.
            text = f"{name} • 0"
        else:
            text = name
        in1 = InlineKeyboardButton(
            text=text,
            callback_data=f"p2pTypePayments_{call_prev_data}_{i[0].id}_{side}",
        )
        inline_markup.add(in1)

    row = nav_row(
        f"p2pPayPage_{side}_{call_prev_data}_{page - 1}" if page > 1 else None,
        (
            f"p2pPayPage_{side}_{call_prev_data}_{page + 1}"
            if page < total_pages
            else None
        ),
    )
    if row:
        inline_markup.rows.append(row)

    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data=side
    )
    inline_markup.add(in2)

    return inline_markup.build()
