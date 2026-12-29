from aiogram.types import InlineKeyboardButton

from src.handlers.keyboards._markup import _MarkupBuilder
from src.system.message_system import _messages


async def deal_offer_view(
    lang_code,
    offer_id,
    back_callback="market",
    primary_text=None,
    reviews_text=None,
    back_text_key="back",
):
    """Ad card buttons: [accept] [reviews] [report] [back].

    ``back_callback`` walks one step back through the directory chain
    (ad card -> offers list); ``primary_text`` defaults to the generic
    accept label, and ``reviews_text`` adds the seller-reviews button.
    """
    inline_markup = _MarkupBuilder(row_width=2)
    buttons = _messages["button"][lang_code]
    inline_markup.add(
        InlineKeyboardButton(
            text=primary_text or buttons["accept_offer"],
            callback_data=f"acceptOffer_{offer_id}",
        )
    )
    if reviews_text:
        inline_markup.add(
            InlineKeyboardButton(
                text=reviews_text, callback_data=f"offerReviews_{offer_id}"
            )
        )
    inline_markup.add(
        InlineKeyboardButton(
            text=buttons["report_offer"], callback_data=f"reportOffer_{offer_id}"
        ),
        InlineKeyboardButton(text=buttons[back_text_key], callback_data=back_callback),
    )
    return inline_markup.build()


async def deal_payment_keyboard(
    lang_code, records, back_callback="market", back_text_key="back"
):
    inline_markup = _MarkupBuilder()
    for payment_id, label in records:
        in1 = InlineKeyboardButton(
            text=label, callback_data=f"dealPayment_{payment_id}"
        )
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code][back_text_key],
        callback_data=back_callback,
    )
    inline_markup.add(in2)
    return inline_markup.build()


async def orders_history(lang_code, orders):
    inline_markup = _MarkupBuilder()
    messages = _messages["message"][lang_code]
    for order in orders:
        status_text = messages.get(f"deal_status_{order.status}", order.status)
        in1 = InlineKeyboardButton(
            text=f"#{order.id} • {order.crypto} {order.count} • {status_text}",
            callback_data=f"viewOrder_{order.id}",
        )
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in2)
    return inline_markup.build()


async def amount_mode_keyboard(
    lang_code, currency, crypto, back_callback="market", back_text_key="back"
):
    """Choose whether the deal amount is entered in fiat or in crypto."""
    inline_markup = _MarkupBuilder(row_width=2)
    buttons = _messages["button"][lang_code]
    inline_markup.add(
        InlineKeyboardButton(
            text=buttons["amount_in_fiat"].format(currency),
            callback_data="amountModeFiat",
        ),
        InlineKeyboardButton(
            text=buttons["amount_in_crypto"].format(crypto),
            callback_data="amountModeCrypto",
        ),
        InlineKeyboardButton(text=buttons[back_text_key], callback_data=back_callback),
    )
    return inline_markup.build()


async def confirm_action_view(lang_code, order_id, final_text_key, final_callback):
    """Confirmation screen: [final action] [back to the order]."""
    inline_markup = _MarkupBuilder(row_width=2)
    buttons = _messages["button"][lang_code]
    inline_markup.add(
        InlineKeyboardButton(
            text=buttons[final_text_key], callback_data=final_callback
        ),
        InlineKeyboardButton(
            text=buttons["back"], callback_data=f"viewOrder_{order_id}"
        ),
    )
    return inline_markup.build()


async def review_keyboard(lang_code, order_id, anonymous=False):
    """Review screen: thumbs up/down, anonymity toggle, back to order."""
    inline_markup = _MarkupBuilder(row_width=2)
    buttons = _messages["button"][lang_code]
    inline_markup.add(
        InlineKeyboardButton(
            text=buttons["review_positive"],
            callback_data=f"reviewPos_{order_id}",
        ),
        InlineKeyboardButton(
            text=buttons["review_negative"],
            callback_data=f"reviewNeg_{order_id}",
        ),
        InlineKeyboardButton(
            text=buttons["review_anon_on" if anonymous else "review_anon_off"],
            callback_data=f"reviewAnon_{order_id}",
        ),
        InlineKeyboardButton(
            text=buttons["back"], callback_data=f"viewOrder_{order_id}"
        ),
    )
    return inline_markup.build()


async def order_view(lang_code, order, role, reviewed_by_me=False):
    inline_markup = _MarkupBuilder(row_width=2)
    buttons = _messages["button"][lang_code]
    if order.status == "awaiting_seller":
        # The offer owner (seller for sell offers, buyer for buy
        # offers) accepts or rejects; the initiator may cancel.
        acceptor_role = "buyer" if order.type_order == "buy" else "seller"
        if role == acceptor_role:
            inline_markup.add(
                InlineKeyboardButton(
                    text=buttons["accept_deal"],
                    callback_data=f"acceptDeal_{order.id}",
                ),
                InlineKeyboardButton(
                    text=buttons["reject_deal"],
                    callback_data=f"rejectDeal_{order.id}",
                ),
            )
        else:
            inline_markup.add(
                InlineKeyboardButton(
                    text=buttons["cancel_deal"],
                    callback_data=f"cancelOrder_{order.id}",
                )
            )
    elif order.status == "created":
        if role == "buyer":
            inline_markup.add(
                InlineKeyboardButton(
                    text=buttons["i_paid"],
                    callback_data=f"confirmPayment_{order.id}",
                ),
                InlineKeyboardButton(
                    text=buttons["cancel_deal"],
                    callback_data=f"cancelOrder_{order.id}",
                ),
            )
        # The seller (fiat receiver) gets no Cancel button here: after
        # acceptance only the payer may cancel (see transition_order);
        # an unpaid deal simply expires at its deadline.
    elif order.status == "paid":
        if role == "seller":
            inline_markup.add(
                InlineKeyboardButton(
                    text=buttons["i_received"],
                    callback_data=f"confirmReceipt_{order.id}",
                )
            )
        inline_markup.add(
            InlineKeyboardButton(
                text=buttons["open_dispute"],
                callback_data=f"disputeOrder_{order.id}",
            )
        )
    elif order.status == "receipt_confirmed":
        if role == "seller":
            inline_markup.add(
                InlineKeyboardButton(
                    text=buttons["send_coins"],
                    callback_data=f"sendCoins_{order.id}",
                )
            )
        inline_markup.add(
            InlineKeyboardButton(
                text=buttons["open_dispute"],
                callback_data=f"disputeOrder_{order.id}",
            )
        )
    elif order.status == "completed":
        if not reviewed_by_me:
            inline_markup.add(
                InlineKeyboardButton(
                    text=buttons["leave_review"],
                    callback_data=f"reviewDeal_{order.id}",
                )
            )
    inline_markup.add(
        InlineKeyboardButton(text=buttons["p2p_order"], callback_data="order_history")
    )
    return inline_markup.build()
