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

from loader import bot, get_bot_username, router
from src.database._common import _normalize_rate_type
from src.database.dbase import DExecute
from src.database.model import parse_payment_ids
from src.filters.filter import fmt_fiat_rate, parse_finite_positive_float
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


def _offer_amount_bounds(offer):
    """Effective (min_fiat, max_fiat, min_crypto, max_crypto) for an offer.

    The effective maximum is the smaller of the published volume and
    the offer's max limit (in fiat terms), converted at the offer rate.
    """
    try:
        count_dec = Decimal(str(offer.count or 0))
        rate_dec = Decimal(str(offer.crypto_rates or 0))
        min_dec = Decimal(str(offer.limit_deals_min or 0))
        max_dec = Decimal(str(offer.limit_deals_max or 0))
    except Exception:
        count_dec = rate_dec = min_dec = max_dec = Decimal("0")
    volume_fiat = count_dec * rate_dec
    max_fiat = volume_fiat if max_dec <= 0 or volume_fiat < max_dec else max_dec
    if rate_dec > 0:
        min_crypto = min_dec / rate_dec
        max_crypto = count_dec if max_dec <= 0 else min(count_dec, max_dec / rate_dec)
    else:
        min_crypto = max_crypto = Decimal("0")
    return min_dec, max_fiat, min_crypto, max_crypto


def _amount_prompt_text(messages, offer, mode):
    """Amount-entry prompt: price + min/max limits for the chosen mode."""
    min_fiat, max_fiat, min_crypto, max_crypto = _offer_amount_bounds(offer)
    action_key = (
        "amount_action_sell"
        if getattr(offer, "type_add", None) == "buy"
        else "amount_action_buy"
    )
    common = {
        "crypto": offer.crypto,
        "currency": offer.currency,
        "action": messages[action_key],
        "rate": _fmt_rate(offer.crypto_rates),
    }
    if mode == "crypto":
        return messages["deal_amount_prompt_crypto"].format(
            **common,
            min=_fmt_grouped(min_crypto),
            max=_fmt_grouped(max_crypto),
        )
    return messages["deal_amount_prompt_fiat"].format(
        **common,
        min=_fmt_grouped(min_fiat),
        max=_fmt_grouped(max_fiat),
    )


# A deal created at a rate far from the market average is usually a
# mistake (or a scam): warn before the user proceeds. The rule: warn
# when |deviation| >= 10% of the market average AND the absolute
# difference is at least 1 whole currency unit.
PRICE_WARNING_THRESHOLD_PCT = Decimal("10")
PRICE_WARNING_MIN_DIFF = Decimal("1")


def _price_deviation(rate_value, market_value):
    """Signed % deviation of an ad rate from the market average.

    Returns the percentage (e.g. Decimal("38.28")) when it is worth
    warning about, else None.
    """
    try:
        rate = Decimal(str(rate_value))
        market = Decimal(str(market_value))
    except Exception:
        return None
    if market <= 0 or rate <= 0:
        return None
    diff = rate - market
    if abs(diff) < PRICE_WARNING_MIN_DIFF:
        return None
    pct = (diff / market * 100).quantize(Decimal("0.01"))
    return pct if abs(pct) >= PRICE_WARNING_THRESHOLD_PCT else None


def _fmt_rate(value) -> str:
    """Fiat rate as money: 6150000 -> '6 150 000.00', 62.4035 -> '62.40'."""
    return fmt_fiat_rate(value)


def _fmt_premium(premium) -> str:
    """Signed percent text without the trailing % (card template adds it)."""
    try:
        value = Decimal(str(premium or 0))
    except Exception:
        value = Decimal("0")
    sign = "+" if value > 0 else ""
    return f"{sign}{format(value.normalize(), 'f')}"


def _fmt_grouped(value) -> str:
    """Grouped amount keeping decimals: 46589.79 -> '46 589.79'."""
    text = _fmt_decimal(value)
    sign = ""
    if text.startswith("-"):
        sign, text = "-", text[1:]
    int_part, dot, frac_part = text.partition(".")
    if int_part.isdigit():
        int_part = f"{int(int_part):,}".replace(",", " ")
    return f"{sign}{int_part}{dot}{frac_part}"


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


def _parse_offer_ctx(parts):
    """viewOffer_{id}[_{payment}_{side}_{sort}_{page}] -> ctx dict.

    Sort tokens contain underscores ("price_desc"), so the tail is
    parsed from the right: last segment is the page, the rest joined
    is the sort mode.
    """
    if len(parts) < 4:
        return {}
    tail = parts[4:]
    page = 1
    if tail:
        try:
            page = int(tail[-1])
            tail = tail[:-1]
        except (TypeError, ValueError):
            page = 1
    sort = "_".join(tail) if tail else "price_asc"
    if sort not in ("price_asc", "price_desc", "new"):
        sort = "price_asc"
    return {
        "payment": parts[2],
        "side": parts[3],
        "sort": sort,
        "page": page,
    }


def _offer_ctx_suffix(ctx):
    if ctx and ctx.get("payment"):
        return (
            f"_{ctx['payment']}_{ctx.get('side', 'sell')}"
            f"_{ctx.get('sort', 'price_asc')}_{ctx.get('page', 1)}"
        )
    return ""


async def _seller_stats(seller_id):
    """(display_name, positive, negative, percent) for the ad card."""
    from src.handlers.user.p2p_profile import _display_name, _reviews

    seller = await DExecute.select_user_all_info(seller_id)
    if seller is None:
        return str(seller_id), 0, 0, 0
    positive, negative, percent = _reviews(seller)
    return _display_name(seller), positive, negative, percent


async def _offer_payment_method_names(offer) -> str:
    """Deduped payment-method names for the ad card (no card masks)."""
    payment_ids = parse_payment_ids(offer.payment_method)
    records_by_id = await DExecute.select_payments_by_ids(offer.id_user, payment_ids)
    names = []
    for payment_id in payment_ids:
        record = records_by_id.get(payment_id)
        if record is None:
            continue
        name = str(record.payment_method or "").strip()
        if name and name not in names:
            names.append(name)
    return ", ".join(names) or "—"


def _terms_block(messages, offer) -> str:
    """Collapsible deal-terms quote for the ad card ("" when unset)."""
    terms = getattr(offer, "terms", None)
    if not terms:
        return ""
    return (
        f"\n{messages['ad_card_terms_label']}\n"
        f"<blockquote expandable>{html.escape(str(terms))}</blockquote>"
    )


def _fiat_per_usd(currency, rates_map):
    """How many units of ``currency`` one USD buys, from the rates map."""
    currency = str(currency or "").upper()
    if currency == "USD":
        return Decimal("1")
    raw = (rates_map or {}).get("USDT" + currency)
    if not raw:
        return None
    try:
        return Decimal(str(raw))
    except Exception:
        return None


def _fast_line(messages, avg_seconds) -> str:
    """'Recent deals accepted within a minute' line, when data is fast."""
    if avg_seconds is None:
        return ""
    if avg_seconds < 60:
        return messages["ad_card_fast_minute"] + "\n"
    if avg_seconds < 3600:
        return (
            messages["ad_card_fast_minutes"].format(
                minutes=max(1, round(avg_seconds / 60))
            )
            + "\n"
        )
    return ""


async def _render_offer_card(call, state, offer, lang_code, ctx=None):
    from src.handlers.user.p2p_profile import (
        PERIOD_ALL,
        _display_name,
        _reviews,
        _trade_stats,
    )

    messages = _messages["message"][lang_code]
    buttons = _messages["button"][lang_code]

    seller = await DExecute.select_user_all_info(offer.id_user)
    if seller is not None:
        positive, negative, reviews_percent = _reviews(seller)
        seller_name = _display_name(seller).lstrip("@")
        seller_currency = getattr(seller, "currency", None)
    else:
        positive = negative = reviews_percent = 0
        seller_name = str(offer.id_user)
        seller_currency = None
    total_reviews = positive + negative

    stats = await _trade_stats(offer.id_user, seller_currency, PERIOD_ALL)
    finished = stats["finished"]
    pct_completed = (
        (Decimal(stats["completed"] * 100) / Decimal(finished)).quantize(
            Decimal("0.01")
        )
        if finished
        else Decimal("0")
    )
    rates = {
        symbol: price
        for symbol, price in (await DExecute.select_all_crypto_rates() or [])
    }
    per_usd = _fiat_per_usd(stats["volume_currency"], rates)
    volume_usd = stats["volume"] / per_usd if per_usd else stats["volume"]
    stats_text = messages["ad_card_stats"].format(
        deals=stats["completed"],
        percent=_fmt_decimal(pct_completed),
        volume=_fmt_grouped(volume_usd.quantize(Decimal("0.01"))),
    )
    fast_line = _fast_line(messages, stats["avg_seconds"])

    try:
        rate_dec = Decimal(str(offer.crypto_rates or 0))
        count_dec = Decimal(str(offer.count or 0))
        min_dec = Decimal(str(offer.limit_deals_min or 0))
        max_dec = Decimal(str(offer.limit_deals_max or 0))
    except Exception:
        rate_dec = count_dec = min_dec = max_dec = Decimal("0")
    if rate_dec > 0:
        min_crypto = min_dec / rate_dec
        max_crypto = count_dec if max_dec <= 0 else min(count_dec, max_dec / rate_dec)
    else:
        min_crypto = max_crypto = Decimal("0")
    max_fiat = max_dec if max_dec > 0 else count_dec * rate_dec

    usd_segment = ""
    offer_per_usd = _fiat_per_usd(offer.currency, rates)
    if offer_per_usd and rate_dec > 0:
        usd_segment = f" · ${_fmt_rate(rate_dec / offer_per_usd)}"

    time_line = ""
    if getattr(offer, "amount_time", None):
        time_line = messages["ad_card_payment_time"].format(minutes=offer.amount_time)
    payment_line = html.escape(await _offer_payment_method_names(offer))
    terms_block = _terms_block(messages, offer)
    if _normalize_rate_type(getattr(offer, "rate_type", None)) == "floating":
        floating_line = messages["ad_card_floating_rate"].format(
            premium=_fmt_premium(getattr(offer, "rate_premium", None))
        )
        terms_block = floating_line + terms_block

    bot_username = await get_bot_username(bot)
    offer_ref = f"#O{offer.id}"
    seller_link = html.escape(seller_name)
    if bot_username:
        offer_ref = (
            f'<a href="https://t.me/{bot_username}?start=O{offer.id}">'
            f"{offer_ref}</a>"
        )
        profile_url = f"https://t.me/{bot_username}?start=u{offer.id_user}o{offer.id}"
        seller_link = f'<a href="{profile_url}">{seller_link}</a>'

    card_key = "ad_card_info_sell" if offer.type_add == "sell" else "ad_card_info_buy"
    text = messages[card_key].format(
        offer_ref=offer_ref,
        seller_link=seller_link,
        crypto=offer.crypto,
        currency=offer.currency,
        stats=stats_text,
        fast_line=fast_line,
        rate=_fmt_rate(rate_dec),
        usd_segment=usd_segment,
        count=_fmt_grouped(count_dec),
        min_fiat=_fmt_grouped(min_dec),
        max_fiat=_fmt_grouped(max_fiat),
        min_crypto=_fmt_grouped(min_crypto),
        max_crypto=_fmt_grouped(max_crypto),
        payment_line=payment_line,
        time_line=time_line,
        terms_block=terms_block,
    )
    if ctx and ctx.get("payment"):
        back_callback = (
            f"offersPage_{offer.crypto}_{ctx['payment']}"
            f"_{ctx.get('side', 'sell')}_{ctx.get('sort', 'price_asc')}"
            f"_{ctx.get('page', 1)}"
        )
    else:
        back_callback = "buy" if offer.type_add == "sell" else "sell"
    primary_key = (
        "buy_offer_button" if offer.type_add == "sell" else "sell_offer_button"
    )
    primary_text = buttons[primary_key].format(offer.crypto)
    reviews_text = buttons["offer_reviews"].format(
        total=total_reviews, percent=reviews_percent
    )
    if state is not None and ctx:
        async with fsm_data(state) as data:
            data["view_ctx"] = ctx
    await call.message.edit_text(
        text,
        reply_markup=await ikb.deal_offer_view(
            lang_code,
            offer.id,
            back_callback=back_callback,
            primary_text=primary_text,
            reviews_text=reviews_text,
        ),
    )


@router.callback_query(F.data.startswith("viewOffer_"))
async def call_view_offer(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    parts = call.data.split("_")
    try:
        offer_id = int(parts[1])
    except (ValueError, IndexError):
        return await call.answer(messages["offer_not_found"], show_alert=True)
    offer = await DExecute.select_offer(offer_id)
    if offer is None or not offer.advertisement:
        return await call.answer(messages["offer_not_found"], show_alert=True)
    if offer.id_user == call.from_user.id:
        return await call.answer(messages["error_deal_own_offer"], show_alert=True)
    await _render_offer_card(call, state, offer, lang_code, _parse_offer_ctx(parts))


async def _load_acceptable_offer(call, offer_id):
    """Offer + (lang, messages) with the usual guards, or (None, ..)."""
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    offer = await DExecute.select_offer(offer_id)
    if offer is None or not offer.advertisement:
        await call.answer(messages["offer_not_found"], show_alert=True)
        return None, lang_code, messages
    if offer.id_user == call.from_user.id:
        await call.answer(messages["error_deal_own_offer"], show_alert=True)
        return None, lang_code, messages
    return offer, lang_code, messages


async def _accept_records(call, offer, messages):
    """Payment records the deal can be paid with (alerts on failure)."""
    if offer.type_add == "buy":
        # The accepting seller is the fiat receiver: they pick one of
        # their own payment records, not the buyer's (offer owner's).
        records = await _actor_payment_records(call.from_user.id)
        if not records:
            await call.answer(
                messages["error_payment_ad"].format(offer.currency),
                show_alert=True,
            )
            return None
    else:
        records = await _offer_payment_records(offer)
        if not records:
            logger.warning(
                "acceptOffer: offer %s has no usable payment records", offer.id
            )
            await call.answer(messages["error_deal_create"], show_alert=True)
            return None
    return records


async def _show_payment_selection(call, state, offer, lang_code, records):
    await state.set_state(DealAccept.payment.state)
    async with fsm_data(state) as data:
        data["offer_id"] = offer.id
        view_ctx = data.get("view_ctx") or {}
    back_callback = f"viewOffer_{offer.id}{_offer_ctx_suffix(view_ctx)}"
    await call.message.edit_text(
        _messages["message"][lang_code]["select_deal_payment"],
        reply_markup=await ikb.deal_payment_keyboard(
            lang_code,
            records,
            back_callback=back_callback,
            back_text_key="back_to_offer",
        ),
    )


async def _begin_accept(call, state, offer, lang_code, messages):
    records = await _accept_records(call, offer, messages)
    if records is None:
        return
    await _show_payment_selection(call, state, offer, lang_code, records)


def _parse_offer_id(call):
    try:
        return int(call.data.split("_")[1])
    except (ValueError, IndexError):
        return None


@router.callback_query(F.data.startswith("acceptOffer_"))
async def call_accept_offer(call: types.CallbackQuery, state: FSMContext):
    offer_id = _parse_offer_id(call)
    user = await DExecute.select_user_all_info(call.from_user.id)
    if offer_id is None:
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"],
            show_alert=True,
        )
    offer, lang_code, messages = await _load_acceptable_offer(call, offer_id)
    if offer is None:
        return

    # Price-deviation warning: if the ad rate is far from the market
    # average, ask for explicit confirmation before creating the deal.
    market = await DExecute.select_market_average_rate(offer.crypto, offer.currency)
    pct = _price_deviation(offer.crypto_rates, market)
    async with fsm_data(state) as data:
        confirmed_for = data.get("price_confirmed_for")
        view_ctx = data.get("view_ctx") or {}
    if pct is not None and confirmed_for != offer.id:
        buttons = _messages["button"][lang_code]
        markup = types.InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    types.InlineKeyboardButton(
                        text=buttons["accept_offer"],
                        callback_data=f"acceptOfferContinue_{offer.id}",
                    )
                ],
                [
                    types.InlineKeyboardButton(
                        text=buttons["back"],
                        callback_data=(
                            f"viewOffer_{offer.id}{_offer_ctx_suffix(view_ctx)}"
                        ),
                    )
                ],
            ]
        )
        return await call.message.edit_text(
            messages["price_deviation_warning"].format(
                pct=_fmt_decimal(abs(pct)),
                market=_fmt_rate(market),
                currency=offer.currency,
                rate=_fmt_rate(offer.crypto_rates),
            ),
            reply_markup=markup,
        )

    await _begin_accept(call, state, offer, lang_code, messages)


@router.callback_query(F.data.startswith("acceptOfferContinue_"))
async def call_accept_offer_continue(call: types.CallbackQuery, state: FSMContext):
    offer_id = _parse_offer_id(call)
    user = await DExecute.select_user_all_info(call.from_user.id)
    if offer_id is None:
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"],
            show_alert=True,
        )
    offer, lang_code, messages = await _load_acceptable_offer(call, offer_id)
    if offer is None:
        return
    async with fsm_data(state) as data:
        data["price_confirmed_for"] = offer.id
    await _begin_accept(call, state, offer, lang_code, messages)


@router.callback_query(F.data == "dealBackToPayment")
async def call_back_to_payment(call: types.CallbackQuery, state: FSMContext):
    """Amount screens -> back to the payment-record selection."""
    async with fsm_data(state) as data:
        offer_id = data.get("offer_id")
    if not offer_id:
        user = await DExecute.select_user_all_info(call.from_user.id)
        return await call.answer(
            _messages["message"][user.lang_code]["error_deal_create"],
            show_alert=True,
        )
    offer, lang_code, messages = await _load_acceptable_offer(call, offer_id)
    if offer is None:
        await state.clear()
        return
    await _begin_accept(call, state, offer, lang_code, messages)


@router.callback_query(F.data.startswith("reportOffer_"))
async def call_report_offer(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    await call.answer(
        _messages["message"][user.lang_code]["report_offer_stub"],
        show_alert=True,
    )


@router.callback_query(F.data.startswith("offerReviews_"))
async def call_offer_reviews(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    offer_id = _parse_offer_id(call)
    offer = await DExecute.select_offer(offer_id) if offer_id is not None else None
    if offer is None:
        return await call.answer(messages["offer_not_found"], show_alert=True)
    seller_name, positive, negative, percent = await _seller_stats(offer.id_user)
    await call.answer(
        messages["p2p_offer_reviews"].format(
            seller=html.escape(seller_name),
            total=positive + negative,
            percent=percent,
            positive=positive,
            negative=negative,
        ),
        show_alert=True,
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

    async with fsm_data(state) as data:
        data["payment_id"] = payment_id
        data["idempotency_key"] = uuid.uuid4().hex

    # Single amount screen (fiat by default); the currency toggle and
    # the Max button live on it — no separate mode-selection step.
    await _begin_amount_entry(call, state, "fiat")


def _amount_entry_keyboard(lang_code, offer, mode, back_callback):
    """[switch currency] [Max amount] [back to the ad] for the amount screen."""
    buttons = _messages["button"][lang_code]
    _, max_fiat, _, max_crypto = _offer_amount_bounds(offer)
    if mode == "crypto":
        toggle_text = buttons["switch_amount_button"].format(offer.currency)
        toggle_callback = "amountModeFiat"
        max_text = buttons["max_amount_button"].format(
            _fmt_grouped(max_crypto), offer.crypto
        )
    else:
        toggle_text = buttons["switch_amount_button"].format(offer.crypto)
        toggle_callback = "amountModeCrypto"
        max_text = buttons["max_amount_button"].format(
            _fmt_grouped(max_fiat), offer.currency
        )
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text=toggle_text, callback_data=toggle_callback
                )
            ],
            [types.InlineKeyboardButton(text=max_text, callback_data="amountMax")],
            [
                types.InlineKeyboardButton(
                    text=buttons["back_to_offer"], callback_data=back_callback
                )
            ],
        ]
    )


async def _begin_amount_entry(call, state, mode):
    """Show the amount screen for ``mode`` (also used as the currency toggle)."""
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    async with fsm_data(state) as data:
        offer_id = data.get("offer_id")
        view_ctx = data.get("view_ctx") or {}
    offer = await DExecute.select_offer(offer_id) if offer_id else None
    if offer is None or not offer.advertisement or offer.id_user == call.from_user.id:
        await state.clear()
        return await call.answer(messages["error_deal_create"], show_alert=True)

    async with fsm_data(state) as data:
        data["amount_mode"] = mode
    await state.set_state(DealAccept.amount.state)

    back_callback = f"viewOffer_{offer.id}{_offer_ctx_suffix(view_ctx)}"
    await call.message.edit_text(
        _amount_prompt_text(messages, offer, mode),
        reply_markup=_amount_entry_keyboard(lang_code, offer, mode, back_callback),
    )


@router.callback_query(
    F.data == "amountModeFiat",
    StateFilter(DealAccept.amount.state, DealAccept.amount_mode.state),
)
async def call_amount_mode_fiat(call: types.CallbackQuery, state: FSMContext):
    await _begin_amount_entry(call, state, "fiat")


@router.callback_query(
    F.data == "amountModeCrypto",
    StateFilter(DealAccept.amount.state, DealAccept.amount_mode.state),
)
async def call_amount_mode_crypto(call: types.CallbackQuery, state: FSMContext):
    await _begin_amount_entry(call, state, "crypto")


@router.callback_query(F.data == "amountMax", StateFilter(DealAccept.amount.state))
async def call_amount_max(call: types.CallbackQuery, state: FSMContext):
    """Create the deal at the maximum available amount in one tap."""
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]

    async with fsm_data(state) as data:
        offer_id = data.get("offer_id")
        payment_id = data.get("payment_id")
        idempotency_key = data.get("idempotency_key")

    offer = await DExecute.select_offer(offer_id) if offer_id else None
    if offer is None or not offer.advertisement or offer.id_user == call.from_user.id:
        await state.clear()
        return await call.answer(messages["error_deal_create"], show_alert=True)

    min_fiat, max_fiat, _, max_crypto = _offer_amount_bounds(offer)
    if max_crypto <= 0 or max_fiat < min_fiat:
        return await call.answer(
            messages["error_deal_amount_limits"].format(
                _fmt_decimal(offer.limit_deals_min),
                _fmt_decimal(offer.limit_deals_max),
                offer.currency,
            ),
            show_alert=True,
        )

    order = await DExecute.create_order(
        offer_id,
        call.from_user.id,
        max_crypto,
        payment_id,
        idempotency_key=idempotency_key,
    )
    await state.clear()
    if order is None:
        return await call.answer(messages["error_deal_create"], show_alert=True)

    await call.answer()
    # The offer owner must accept or reject this deal first.
    await notify_order_event(order, _acceptor_id(order), "notify_deal_created")
    await call.message.answer(
        await _order_text(order, call.from_user.id, lang_code),
        reply_markup=await ikb.order_view(
            lang_code, order, _role(order, call.from_user.id)
        ),
    )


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
