"""Deal (order) flow: accepting offers and driving orders through their
lifecycle. Browsing/payment-method selection lives in sell.py/buy.py.

Every mutating callback re-loads the order scoped to the caller and lets
the DB layer enforce roles and the current status — callback_data is
fully client-controlled, so nothing here trusts ids from the client
beyond using them as lookup keys.
"""

import html
import logging
import uuid
from decimal import Decimal

from aiogram import F, exceptions, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database.dbase import DExecute
from src.database.model import parse_payment_ids
from src.filters.filter import parse_finite_positive_float
from src.handlers.keyboards import inline_keyboards as ikb
from src.states.state import DealAccept, ReviewState, fsm_data
from src.system.message_system import _messages
from src.system.order_notifications import notify_order_event
from src.system.timezones import format_user_datetime

logger = logging.getLogger(__name__)


def _role(order, user_id):
    return "buyer" if order.buyer_id == user_id else "seller"


def _fmt_decimal(value) -> str:
    """Human amount: Decimal('100.00000000') -> '100', '64.31660000' -> '64.3166'.

    Quantized to the 8-decimal amounts scale first, so computed products
    like count*rate (157.347111968508) display as 157.34711197.
    """
    try:
        quantized = Decimal(str(value)).quantize(Decimal("0.00000001"))
        return format(quantized.normalize(), "f")
    except Exception:
        return str(value)


def _acceptor_id(order):
    """Offer owner who must accept/reject first (seller for sell
    offers, buyer for buy offers)."""
    return order.buyer_id if order.type_order == "buy" else order.seller_id


def _compute_amounts(mode, parsed_value, rate_dec):
    """(crypto_amount, fiat_amount) for a user-entered deal amount.

    ``mode`` is "fiat" (the user entered a fiat sum) or "crypto"
    (the user entered a crypto sum); conversion uses the offer rate.
    """
    value_dec = Decimal(str(parsed_value))
    if mode == "crypto":
        return value_dec, value_dec * rate_dec
    return value_dec / rate_dec, value_dec


def _amount_prompt_text(messages, offer, mode):
    """Amount-entry prompt for the chosen mode, with formatted bounds."""
    try:
        count_dec = Decimal(str(offer.count or 0))
        rate_dec = Decimal(str(offer.crypto_rates or 0))
        min_dec = Decimal(str(offer.limit_deals_min or 0))
        max_dec = Decimal(str(offer.limit_deals_max or 0))
    except Exception:
        count_dec = rate_dec = min_dec = max_dec = Decimal("0")
    if mode == "crypto":
        min_crypto = min_dec / rate_dec if rate_dec > 0 else Decimal("0")
        max_crypto = (
            count_dec
            if max_dec <= 0 or rate_dec <= 0
            else min(count_dec, max_dec / rate_dec)
        )
        return messages["enter_deal_amount_crypto"].format(
            offer.crypto,
            _fmt_decimal(max_crypto),
            offer.crypto,
            _fmt_decimal(min_crypto),
            offer.crypto,
        )
    volume_fiat = count_dec * rate_dec
    effective_max = volume_fiat if max_dec <= 0 or volume_fiat < max_dec else max_dec
    return messages["enter_deal_amount"].format(
        offer.currency,
        _fmt_decimal(min_dec),
        _fmt_decimal(effective_max),
    )


def _status_text(lang_code, status):
    return _messages["message"][lang_code].get(f"deal_status_{status}", status)


async def _offer_payment_records(offer):
    """(payment_id, label) pairs for the offer owner's payment records."""
    payment_ids = parse_payment_ids(offer.payment_method)
    records_by_id = await DExecute.select_payments_by_ids(offer.id_user, payment_ids)
    records = []
    for payment_id in payment_ids:
        record = records_by_id.get(payment_id)
        if record is None:
            continue
        masked = "*" + record.payment_data[-4:] if record.payment_data else ""
        label = f"{record.payment_method} {masked}".strip()
        records.append((payment_id, label))
    return records


async def _actor_payment_records(user_id):
    """(payment_id, label) pairs for every payment record of a user."""
    rows = await DExecute.select_payments_method(user_id, False) or []
    records = []
    for row in rows:
        record = row[0]
        masked = "*" + record.payment_data[-4:] if record.payment_data else ""
        label = f"{record.payment_method} {masked}".strip()
        records.append((record.id, label))
    return records


async def _order_text(order, user_id, lang_code):
    messages = _messages["message"][lang_code]
    role = _role(order, user_id)
    counterparty = order.seller_id if role == "buyer" else order.buyer_id
    # The fiat account always belongs to the seller (the fiat receiver).
    payment = await DExecute.select_payment_info(order.seller_id, order.payment_id)
    # payment_data is free-form user input rendered into an HTML message
    # shown to the counterparty: escape it (phishing/markup injection).
    payment_method = (
        html.escape(payment.payment_method)
        if payment and payment.payment_method
        else "—"
    )
    # Until the deal is accepted, the fiat payer (buyer) must not see
    # the full requisites: paying before acceptance would leave the
    # sent-money window unprotected if the deal is then rejected.
    # (The receiver is the buyer-side acceptor only on buy offers,
    # hence keying on the payer rather than the initiator/acceptor.)
    show_payment_data = not (
        order.status == "awaiting_seller" and user_id == order.buyer_id
    )
    payment_data = (
        html.escape(payment.payment_data)
        if payment and payment.payment_data and show_payment_data
        else "—"
    )
    side_key = "deal_side_sell" if order.type_order == "sell" else "deal_side_buy"

    if order.status == "awaiting_seller":
        hint_key = (
            "order_hint_awaiting_acceptor"
            if user_id == _acceptor_id(order)
            else "order_hint_awaiting_initiator"
        )
    elif order.status == "created":
        hint_key = (
            "order_hint_buyer_created"
            if role == "buyer"
            else "order_hint_seller_created"
        )
    elif order.status == "paid":
        hint_key = (
            "order_hint_seller_paid" if role == "seller" else "order_hint_buyer_paid"
        )
    elif order.status == "receipt_confirmed":
        hint_key = (
            "order_hint_seller_receipt_confirmed"
            if role == "seller"
            else "order_hint_buyer_receipt_confirmed"
        )
    elif order.status == "disputed":
        hint_key = "order_hint_disputed"
    else:
        hint_key = "order_hint_final"

    expires_line = ""
    if order.status in ("created", "awaiting_seller") and order.expires_at is not None:
        viewer_timezone = await DExecute.get_user_timezone(user_id)
        line_key = (
            "order_expires_line"
            if order.status == "created"
            else "order_accept_by_line"
        )
        expires_line = messages[line_key].format(
            expires=format_user_datetime(order.expires_at, viewer_timezone)
        )

    return messages["order_info"].format(
        order_id=order.id,
        status=_status_text(lang_code, order.status),
        side=messages[side_key],
        count=_fmt_decimal(order.count),
        crypto=order.crypto,
        fiat=_fmt_decimal(order.amount_fiat),
        currency=order.currency,
        rate=_fmt_decimal(order.crypto_rate),
        payment_method=payment_method,
        payment_data=payment_data,
        counterparty=counterparty,
        expires_line=expires_line,
        hint=messages[hint_key],
    )


async def _show_order(call, order, user_id, lang_code, alert=None):
    text = await _order_text(order, user_id, lang_code)
    reviewed = (
        await DExecute.has_order_review(order.id, user_id)
        if order.status == "completed"
        else False
    )
    markup = await ikb.order_view(
        lang_code, order, _role(order, user_id), reviewed_by_me=reviewed
    )
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except exceptions.TelegramBadRequest:
        logger.debug("Order message not modified for order %s", order.id)
    if alert:
        await call.answer(alert, show_alert=False)


@router.callback_query(F.data == "order_history")
async def call_order_history(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    orders = await DExecute.select_user_orders(call.from_user.id)
    text_key = "orders_title" if orders else "orders_empty"
    await call.message.edit_text(
        _messages["message"][lang_code][text_key],
        reply_markup=await ikb.orders_history(lang_code, orders),
    )


@router.callback_query(F.data.startswith("viewOrder_"))
async def call_view_order(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    try:
        order_id = int(call.data.split("_")[1])
    except ValueError:
        return await call.answer(
            _messages["message"][lang_code]["order_not_found"], show_alert=True
        )
    order = await DExecute.select_order(order_id, id_user=call.from_user.id)
    if order is None:
        return await call.answer(
            _messages["message"][lang_code]["order_not_found"], show_alert=True
        )
    await _show_order(call, order, call.from_user.id, lang_code)


@router.callback_query(F.data.startswith("viewOffer_"))
async def call_view_offer(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    try:
        offer_id = int(call.data.split("_")[1])
    except ValueError:
        return await call.answer(messages["offer_not_found"], show_alert=True)
    offer = await DExecute.select_offer(offer_id)
    if offer is None or not offer.advertisement:
        return await call.answer(messages["offer_not_found"], show_alert=True)
    if offer.id_user == call.from_user.id:
        return await call.answer(messages["error_deal_own_offer"], show_alert=True)
    records = await _offer_payment_records(offer)
    payment_lines = "\n".join(f"• {label}" for _, label in records) or "—"
    side_key = "deal_side_sell" if offer.type_add == "sell" else "deal_side_buy"
    text = messages["deal_offer_info"].format(
        offer_id=offer.id,
        side=messages[side_key],
        rate=_fmt_decimal(offer.crypto_rates),
        currency=offer.currency,
        count=_fmt_decimal(offer.count),
        crypto=offer.crypto,
        min=_fmt_decimal(offer.limit_deals_min),
        max=_fmt_decimal(offer.limit_deals_max),
        payment_lines=payment_lines,
    )
    await call.message.edit_text(
        text, reply_markup=await ikb.deal_offer_view(lang_code, offer.id)
    )


@router.callback_query(F.data.startswith("acceptOffer_"))
async def call_accept_offer(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    try:
        offer_id = int(call.data.split("_")[1])
    except ValueError:
        return await call.answer(messages["offer_not_found"], show_alert=True)
    offer = await DExecute.select_offer(offer_id)
    if offer is None or not offer.advertisement:
        return await call.answer(messages["offer_not_found"], show_alert=True)
    if offer.id_user == call.from_user.id:
        return await call.answer(messages["error_deal_own_offer"], show_alert=True)
    if offer.type_add == "buy":
        # The accepting seller is the fiat receiver: they pick one of
        # their own payment records, not the buyer's (offer owner's).
        records = await _actor_payment_records(call.from_user.id)
        if not records:
            return await call.answer(
                messages["error_payment_ad"].format(offer.currency), show_alert=True
            )
    else:
        records = await _offer_payment_records(offer)
        if not records:
            logger.warning(
                "acceptOffer: offer %s has no usable payment records", offer_id
            )
            return await call.answer(messages["error_deal_create"], show_alert=True)
    await state.set_state(DealAccept.payment.state)
    async with fsm_data(state) as data:
        data["offer_id"] = offer_id
    await call.message.edit_text(
        messages["select_deal_payment"],
        reply_markup=await ikb.deal_payment_keyboard(lang_code, records),
    )


@router.callback_query(
    F.data.startswith("dealPayment_"), StateFilter(DealAccept.payment.state)
)
async def call_deal_payment(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    try:
        payment_id = int(call.data.split("_")[1])
    except ValueError:
        return await call.answer(messages["payment_not_found"], show_alert=True)
    async with fsm_data(state) as data:
        offer_id = data.get("offer_id")
    offer = await DExecute.select_offer(offer_id) if offer_id else None
    if offer is None:
        await state.clear()
        return await call.answer(messages["payment_not_found"], show_alert=True)
    # Fiat receiver: the offer owner for sell offers, the accepting
    # actor (seller) for buy offers.
    fiat_owner_id = offer.id_user if offer.type_add == "sell" else call.from_user.id
    if (
        offer.id_user == call.from_user.id
        or (
            offer.type_add == "sell"
            and payment_id not in parse_payment_ids(offer.payment_method)
        )
        or await DExecute.select_payment_info(fiat_owner_id, payment_id) is None
    ):
        await state.clear()
        return await call.answer(messages["payment_not_found"], show_alert=True)

    await state.set_state(DealAccept.amount_mode.state)
    async with fsm_data(state) as data:
        data["payment_id"] = payment_id
        data["idempotency_key"] = uuid.uuid4().hex

    await call.message.edit_text(
        messages["select_amount_currency"],
        reply_markup=await ikb.amount_mode_keyboard(
            lang_code, offer.currency, offer.crypto
        ),
    )


async def _begin_amount_entry(call, state, mode):
    """Fix the amount currency (fiat/crypto) and prompt for the amount."""
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    async with fsm_data(state) as data:
        offer_id = data.get("offer_id")
    offer = await DExecute.select_offer(offer_id) if offer_id else None
    if offer is None or not offer.advertisement or offer.id_user == call.from_user.id:
        await state.clear()
        return await call.answer(messages["error_deal_create"], show_alert=True)

    async with fsm_data(state) as data:
        data["amount_mode"] = mode
    await state.set_state(DealAccept.amount.state)

    markup = types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text=_messages["button"][lang_code]["back"],
                    callback_data="market",
                )
            ]
        ]
    )
    await call.message.edit_text(
        _amount_prompt_text(messages, offer, mode), reply_markup=markup
    )


@router.callback_query(
    F.data == "amountModeFiat", StateFilter(DealAccept.amount_mode.state)
)
async def call_amount_mode_fiat(call: types.CallbackQuery, state: FSMContext):
    await _begin_amount_entry(call, state, "fiat")


@router.callback_query(
    F.data == "amountModeCrypto", StateFilter(DealAccept.amount_mode.state)
)
async def call_amount_mode_crypto(call: types.CallbackQuery, state: FSMContext):
    await _begin_amount_entry(call, state, "crypto")


@router.message(StateFilter(DealAccept.amount.state))
async def call_deal_amount(message: types.Message, state: FSMContext):
    user = await DExecute.select_user_all_info(message.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]

    input_amount = parse_finite_positive_float(message.text)
    if input_amount is None:
        return await message.answer(messages["error_invalid_value"])

    async with fsm_data(state) as data:
        offer_id = data.get("offer_id")
        payment_id = data.get("payment_id")
        idempotency_key = data.get("idempotency_key")
        amount_mode = data.get("amount_mode", "fiat")

    offer = await DExecute.select_offer(offer_id) if offer_id else None
    if (
        offer is None
        or not offer.advertisement
        or offer.id_user == message.from_user.id
    ):
        await state.clear()
        return await message.answer(messages["error_deal_create"])

    limits_error = messages["error_deal_amount_limits"].format(
        _fmt_decimal(offer.limit_deals_min),
        _fmt_decimal(offer.limit_deals_max),
        offer.currency,
    )
    rate_dec = Decimal(str(offer.crypto_rates))
    if rate_dec <= 0:
        return await message.answer(limits_error)
    crypto_amount, fiat_dec = _compute_amounts(amount_mode, input_amount, rate_dec)
    min_dec = Decimal(str(offer.limit_deals_min or 0))
    max_dec = Decimal(str(offer.limit_deals_max or 0))
    if fiat_dec < min_dec or (max_dec > 0 and fiat_dec > max_dec):
        return await message.answer(limits_error)
    available_dec = Decimal(str(offer.count or 0))
    if crypto_amount > available_dec:
        return await message.answer(
            messages["error_deal_insufficient_volume"].format(
                _fmt_decimal(available_dec),
                offer.crypto,
                _fmt_decimal(available_dec * rate_dec),
                offer.currency,
            )
        )

    order = await DExecute.create_order(
        offer_id,
        message.from_user.id,
        crypto_amount,
        payment_id,
        idempotency_key=idempotency_key,
    )
    await state.clear()
    if order is None:
        return await message.answer(messages["error_deal_create"])

    # The offer owner must accept or reject this deal first.
    await notify_order_event(order, _acceptor_id(order), "notify_deal_created")

    text = await _order_text(order, message.from_user.id, lang_code)
    await message.answer(
        text,
        reply_markup=await ikb.order_view(
            lang_code, order, _role(order, message.from_user.id)
        ),
    )


async def _transition(call: types.CallbackQuery, action: str, alert_key: str):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    try:
        order_id = int(call.data.split("_")[1])
    except ValueError:
        return await call.answer(messages["order_not_found"], show_alert=True)
    order = await DExecute.select_order(order_id, id_user=call.from_user.id)
    if order is None:
        return await call.answer(messages["order_not_found"], show_alert=True)
    updated = await DExecute.transition_order(order_id, call.from_user.id, action)
    if not updated:
        return await call.answer(messages["error_deal_state"], show_alert=True)
    if action == "dispute":
        logger.warning(
            "Order %s disputed by user %s (escrow frozen)",
            order_id,
            call.from_user.id,
        )
    fresh = await DExecute.select_order(order_id, id_user=call.from_user.id)
    if fresh is None:
        return await call.answer(messages["order_not_found"], show_alert=True)
    counterparty_id = (
        fresh.seller_id if call.from_user.id == fresh.buyer_id else fresh.buyer_id
    )
    notify_map = {
        "accept": (counterparty_id, "notify_deal_accepted"),
        "reject": (counterparty_id, "notify_deal_cancelled"),
        "confirm_payment": (fresh.seller_id, "notify_payment_confirmed"),
        "confirm_receipt": (fresh.buyer_id, "notify_receipt_confirmed"),
        "send_coins": (fresh.buyer_id, "notify_deal_completed"),
        "cancel": (counterparty_id, "notify_deal_cancelled"),
        "dispute": (counterparty_id, "notify_dispute_opened"),
    }
    notify_recipient, notify_key = notify_map[action]
    await notify_order_event(fresh, notify_recipient, notify_key)
    await _show_order(
        call, fresh, call.from_user.id, lang_code, alert=messages[alert_key]
    )


@router.callback_query(F.data.startswith("acceptDeal_"))
async def call_accept_deal(call: types.CallbackQuery):
    await _transition(call, "accept", "deal_accepted_alert")


@router.callback_query(F.data.startswith("rejectDeal_"))
async def call_reject_deal(call: types.CallbackQuery):
    await _transition(call, "reject", "cancel_deal_alert")


async def _order_for_prompt(call, expected_role):
    """Load the order scoped to the caller for a confirmation screen.

    Returns (order, lang_code, messages) or (None, lang_code, messages)
    after answering with an alert when the caller may not proceed.
    """
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    try:
        order_id = int(call.data.split("_")[1])
    except ValueError:
        await call.answer(messages["order_not_found"], show_alert=True)
        return None, lang_code, messages
    order = await DExecute.select_order(order_id, id_user=call.from_user.id)
    if order is None:
        await call.answer(messages["order_not_found"], show_alert=True)
        return None, lang_code, messages
    if _role(order, call.from_user.id) != expected_role:
        await call.answer(messages["error_deal_state"], show_alert=True)
        return None, lang_code, messages
    return order, lang_code, messages


@router.callback_query(F.data.startswith("confirmPayment_"))
async def call_confirm_payment_ask(call: types.CallbackQuery):
    order, lang_code, messages = await _order_for_prompt(call, "buyer")
    if order is None:
        return
    await call.message.edit_text(
        messages["confirm_payment_prompt"],
        reply_markup=await ikb.confirm_action_view(
            lang_code,
            order.id,
            "confirm_payment_final",
            f"confirmPaymentYes_{order.id}",
        ),
    )


@router.callback_query(F.data.startswith("confirmPaymentYes_"))
async def call_confirm_payment(call: types.CallbackQuery):
    await _transition(call, "confirm_payment", "payment_confirmed_alert")


@router.callback_query(F.data.startswith("confirmReceipt_"))
async def call_confirm_receipt(call: types.CallbackQuery):
    await _transition(call, "confirm_receipt", "receipt_confirmed_alert")


@router.callback_query(F.data.startswith("sendCoins_"))
async def call_send_coins_ask(call: types.CallbackQuery):
    order, lang_code, messages = await _order_for_prompt(call, "seller")
    if order is None:
        return
    await call.message.edit_text(
        messages["send_coins_prompt"],
        reply_markup=await ikb.confirm_action_view(
            lang_code, order.id, "send_coins", f"sendCoinsYes_{order.id}"
        ),
    )


@router.callback_query(F.data.startswith("sendCoinsYes_"))
async def call_send_coins(call: types.CallbackQuery):
    await _transition(call, "send_coins", "deal_completed_alert")


@router.callback_query(F.data.startswith("cancelOrder_"))
async def call_cancel_order(call: types.CallbackQuery):
    await _transition(call, "cancel", "cancel_deal_alert")


@router.callback_query(F.data.startswith("disputeOrder_"))
async def call_dispute_order(call: types.CallbackQuery):
    await _transition(call, "dispute", "dispute_opened_alert")


def _parse_order_id(call) -> int | None:
    try:
        return int(call.data.split("_")[1])
    except (ValueError, IndexError):
        return None


@router.callback_query(F.data.startswith("reviewDeal_"))
async def call_review_deal(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    order_id = _parse_order_id(call)
    order = (
        await DExecute.select_order(order_id, id_user=call.from_user.id)
        if order_id is not None
        else None
    )
    if order is None:
        return await call.answer(messages["order_not_found"], show_alert=True)
    if order.status != "completed":
        return await call.answer(messages["error_deal_state"], show_alert=True)
    if await DExecute.has_order_review(order.id, call.from_user.id):
        return await call.answer(messages["review_already_alert"], show_alert=True)

    await state.set_state(ReviewState.choose.state)
    async with fsm_data(state) as data:
        data["order_id"] = order.id
        data["anonymous"] = False
    await call.message.edit_text(
        messages["review_screen_text"],
        reply_markup=await ikb.review_keyboard(lang_code, order.id, False),
    )


@router.callback_query(F.data.startswith("reviewAnon_"))
async def call_review_anon(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    order_id = _parse_order_id(call)
    if order_id is None:
        return await call.answer(messages["order_not_found"], show_alert=True)

    async with fsm_data(state) as data:
        anonymous = not bool(data.get("anonymous", False))
        data["anonymous"] = anonymous
    await call.message.edit_text(
        messages["review_screen_text"],
        reply_markup=await ikb.review_keyboard(lang_code, order_id, anonymous),
    )


async def _submit_review(call: types.CallbackQuery, state: FSMContext, rating: int):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    order_id = _parse_order_id(call)
    if order_id is None:
        return await call.answer(messages["order_not_found"], show_alert=True)

    async with fsm_data(state) as data:
        anonymous = bool(data.get("anonymous", False))
    ok = await DExecute.create_order_review(
        order_id, call.from_user.id, rating, anonymous
    )
    await state.clear()
    if not ok:
        return await call.answer(messages["review_already_alert"], show_alert=True)

    order = await DExecute.select_order(order_id, id_user=call.from_user.id)
    if order is None:
        return await call.answer(messages["order_not_found"], show_alert=True)
    await _show_order(
        call,
        order,
        call.from_user.id,
        lang_code,
        alert=messages["review_submitted_alert"],
    )


@router.callback_query(F.data.startswith("reviewPos_"))
async def call_review_positive(call: types.CallbackQuery, state: FSMContext):
    await _submit_review(call, state, 1)


@router.callback_query(F.data.startswith("reviewNeg_"))
async def call_review_negative(call: types.CallbackQuery, state: FSMContext):
    await _submit_review(call, state, -1)
