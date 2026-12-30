import logging
from decimal import Decimal

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database._common import _effective_offer_rate
from src.database.dbase import DExecute
from src.filters.filter import limits, parse_finite_positive_float
from src.handlers.keyboards import inline_keyboards as ikb
from src.states.state import MarketFilter, fsm_data
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


@router.callback_query(F.data == "sell")
async def sell_crypto(call: types.CallbackQuery):
    logger.debug("sell menu opened")
    user = await DExecute.select_user_all_info(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_sell"],
        reply_markup=await ikb.market_sell(user.lang_code, call.from_user.id),
    )


@router.callback_query(F.data.startswith("p2pSellType_"))
async def sell_pay(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    p2p_currency = await DExecute.select_user_p2p_market(call.from_user.id)

    if p2p_currency is None:
        logger.warning(
            "sell_pay: no P2P market settings for user %s", call.from_user.id
        )
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_payment_sell"].format(
            p2p_currency.currency_market
        ),
        reply_markup=await ikb.select_sell_payment_method_type(
            user.lang_code,
            p2p_currency.currency_market,
            call.data.split("_")[1],
        ),
    )


def _fmt_decimal(value) -> str:
    """Human amount: Decimal('100.00000000') -> '100', quantized to 8dp."""
    try:
        quantized = Decimal(str(value)).quantize(Decimal("0.00000001"))
        return format(quantized.normalize(), "f")
    except Exception:
        return str(value)


def _offer_rate(offer):
    raw = getattr(offer, "effective_rate", None)
    if raw is None:
        raw = getattr(offer, "crypto_rates", None)
    try:
        return Decimal(str(raw or 0))
    except Exception:
        return Decimal("0")


def _sort_offers(offers, sort):
    def _rate(offer):
        return _offer_rate(offer)

    if sort == "price_desc":
        return sorted(offers, key=_rate, reverse=True)
    if sort == "new":
        return sorted(offers, key=lambda o: o.id or 0, reverse=True)
    return sorted(offers, key=_rate)


def _filter_offers_by_amount(offers, amount_dec):
    """Offers that can serve a deal of exactly ``amount_dec`` fiat."""
    out = []
    for offer in offers:
        try:
            rate = _offer_rate(offer)
            min_dec = Decimal(str(offer.limit_deals_min or 0))
            max_dec = Decimal(str(offer.limit_deals_max or 0))
            count_dec = Decimal(str(offer.count or 0))
        except Exception:
            continue
        if rate <= 0:
            continue
        if amount_dec < min_dec or (max_dec > 0 and amount_dec > max_dec):
            continue
        if amount_dec / rate > count_dec:
            continue
        out.append(offer)
    return out


async def _fiat_bounds(currency, coin, amount):
    """Global fiat min/max for the market currency (listing limits).

    The offers amount filter requires > 500₽ and < 5 000 000₽ for RUB
    markets (above the 100₽ ad-creation minimum, per product spec).
    """
    try:
        min_limit, max_limit, _, _ = await limits(currency, coin, 1, amount)
    except Exception:
        return Decimal("0"), None
    if min_limit is None:
        return Decimal("0"), None
    min_dec = Decimal(str(min_limit))
    if currency == "RUB":
        min_dec = max(min_dec, Decimal("500"))
    return min_dec, (Decimal(str(max_limit)) if max_limit else None)


async def _show_offers(call, coin, payment_id, side, page=1, sort=None, state=None):
    user = await DExecute.select_user_all_info(call.from_user.id)

    user_p2p_market = await DExecute.select_user_p2p_market(call.from_user.id)

    if user_p2p_market is None:
        logger.warning(
            "give_offers_users: no P2P market settings for user %s", call.from_user.id
        )
        if isinstance(call, types.CallbackQuery):
            return await call.answer(
                _messages["message"][user.lang_code]["error_ad_crypto_rate"],
                show_alert=True,
            )
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"]
        )

    type_filter = "buy" if side == "sell" else "sell"
    offers = await DExecute.select_advertisement_user_method(
        coin, user_p2p_market.currency_market, str(payment_id), type_filter
    )
    visible = [o for o in (offers or []) if o.id_user != call.from_user.id]
    try:
        rates_map = {
            symbol: price
            for symbol, price in (await DExecute.select_all_crypto_rates() or [])
        }
    except Exception:
        rates_map = {}
    for _offer in visible:
        try:
            _offer.effective_rate = _effective_offer_rate(_offer, rates_map)
        except Exception:
            pass

    # Amount filter + sort context persisted in FSM across pagination.
    filter_amount = None
    if state is not None:
        data = await state.get_data()
        ctx_matches = (
            data.get("filter_coin") == coin
            and str(data.get("filter_payment")) == str(payment_id)
            and data.get("filter_side") == side
        )
        if ctx_matches:
            if sort is None and data.get("filter_sort") in (
                "price_asc",
                "price_desc",
                "new",
            ):
                sort = data["filter_sort"]
            if data.get("filter_amount") is not None:
                try:
                    filter_amount = Decimal(str(data["filter_amount"]))
                except Exception:
                    filter_amount = None

    if sort not in ("price_asc", "price_desc", "new"):
        sort = "price_asc" if side == "buy" else "price_desc"

    if state is not None:
        async with fsm_data(state) as data:
            data["filter_coin"] = coin
            data["filter_payment"] = str(payment_id)
            data["filter_side"] = side
            data["filter_sort"] = sort
            data["filter_amount"] = (
                str(filter_amount) if filter_amount is not None else None
            )

    visible = _sort_offers(visible, sort)
    if filter_amount is not None:
        visible = _filter_offers_by_amount(visible, filter_amount)

    logger.debug(
        "deal offers for user %s side=%s sort=%s filter=%s: %s",
        call.from_user.id,
        side,
        sort,
        filter_amount,
        len(visible),
    )

    lang_code = user.lang_code
    seller_names = await DExecute.select_user_display_names(
        [o.id_user for o in visible]
    )

    payment_label = str(payment_id)
    try:
        for row in await DExecute.select_payments() or []:
            admin = row[0]
            if str(admin.id) == str(payment_id):
                idx = 1 if lang_code == "ru" else 0
                parts = admin.name.split("_")
                payment_label = parts[idx] if len(parts) > idx else parts[0]
                break
    except Exception:
        logger.debug("payment label lookup failed", exc_info=True)

    if visible:
        sort_line_key = {
            "price_asc": "offers_sort_line_asc",
            "price_desc": "offers_sort_line_desc",
            "new": "offers_sort_line_new",
        }[sort]
        info_key = (
            "offers_found_info_buy" if side == "buy" else "offers_found_info_sell"
        )
        text = "\n\n".join(
            [
                _messages["message"][lang_code][info_key].format(
                    crypto=coin,
                    currency=user_p2p_market.currency_market,
                    payment=payment_label,
                ),
                _messages["message"][lang_code][sort_line_key],
                _messages["message"][lang_code]["offers_found_title"],
            ]
        )
    else:
        text = _messages["message"][lang_code]["no_offers_found"]

    markup = await ikb.offers_for_deal(
        lang_code,
        visible,
        side,
        page=page,
        page_base=f"offersPage_{coin}_{payment_id}_{side}_{sort}",
        coin=coin,
        payment_id=str(payment_id),
        sort=sort,
        filter_amount=filter_amount,
        seller_names=seller_names,
    )
    if isinstance(call, types.CallbackQuery):
        await call.message.edit_text(text, reply_markup=markup)
    else:
        await call.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("p2pTypePayments_"))
async def give_offers_users(call: types.CallbackQuery, state: FSMContext):
    call_data = call.data.split("_")
    side = call_data[3] if len(call_data) > 3 else "sell"
    # Entering the list from payment-method selection starts unfiltered.
    async with fsm_data(state) as data:
        data["filter_amount"] = None
    await _show_offers(call, call_data[1], call_data[2], side, state=state)


@router.callback_query(F.data.startswith("offersPage_"))
async def offers_page(call: types.CallbackQuery, state: FSMContext):
    # offersPage_{coin}_{payment_id}_{side}[_{sort}]_{page}; sort tokens
    # contain underscores ("price_desc"), so parse the tail from the
    # right: last segment is the page, the rest joined is the sort.
    # The sort-less form (buttons rendered before sorting existed) is
    # still accepted.
    parts = call.data.split("_")
    coin = parts[1] if len(parts) > 1 else ""
    payment_id = parts[2] if len(parts) > 2 else ""
    side = parts[3] if len(parts) > 3 else "sell"
    tail = parts[4:]
    page_num = 1
    if tail:
        try:
            page_num = int(tail[-1])
            tail = tail[:-1]
        except ValueError:
            page_num = 1
    sort = "_".join(tail) if tail else None
    if sort not in ("price_asc", "price_desc", "new"):
        sort = None
    await _show_offers(
        call, coin, payment_id, side, page=page_num, sort=sort, state=state
    )


@router.callback_query(F.data == "offersFilter")
async def offers_filter(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    p2p_currency = await DExecute.select_user_p2p_market(call.from_user.id)
    data = await state.get_data()
    if p2p_currency is None or not data.get("filter_coin"):
        return await call.answer(messages["error_deal_create"], show_alert=True)

    currency = p2p_currency.currency_market
    min_dec, max_dec = await _fiat_bounds(currency, data["filter_coin"], 1)
    await state.set_state(MarketFilter.amount.state)
    markup = types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text=_messages["button"][lang_code]["back"],
                    callback_data="offersFilterBack",
                )
            ]
        ]
    )
    await call.message.edit_text(
        messages["filter_amount_prompt"].format(
            currency,
            _fmt_decimal(min_dec),
            _fmt_decimal(max_dec if max_dec is not None else min_dec),
        ),
        reply_markup=markup,
    )


@router.callback_query(F.data == "offersFilterBack")
async def offers_filter_back(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(None)
    data = await state.get_data()
    if not data.get("filter_coin"):
        return await call.answer(await _lang_text(call), show_alert=True)
    await _show_offers(
        call,
        data["filter_coin"],
        data.get("filter_payment"),
        data.get("filter_side", "sell"),
        sort=data.get("filter_sort"),
        state=state,
    )


async def _lang_text(call):
    user = await DExecute.select_user_all_info(call.from_user.id)
    return _messages["message"][user.lang_code]["error_deal_create"]


@router.callback_query(F.data == "offersResetFilter")
async def offers_reset_filter(call: types.CallbackQuery, state: FSMContext):
    async with fsm_data(state) as data:
        data["filter_amount"] = None
    await state.set_state(None)
    data = await state.get_data()
    if not data.get("filter_coin"):
        return await call.answer(await _lang_text(call), show_alert=True)
    await _show_offers(
        call,
        data["filter_coin"],
        data.get("filter_payment"),
        data.get("filter_side", "sell"),
        page=1,
        sort=data.get("filter_sort"),
        state=state,
    )


@router.message(StateFilter(MarketFilter.amount.state))
async def offers_filter_amount(message: types.Message, state: FSMContext):
    user = await DExecute.select_user_all_info(message.from_user.id)
    lang_code = user.lang_code
    messages = _messages["message"][lang_code]
    amount = parse_finite_positive_float(message.text)
    if amount is None:
        return await message.answer(messages["error_invalid_value"])

    p2p_currency = await DExecute.select_user_p2p_market(message.from_user.id)
    data = await state.get_data()
    if p2p_currency is None or not data.get("filter_coin"):
        await state.set_state(None)
        return await message.answer(messages["error_deal_create"])

    currency = p2p_currency.currency_market
    amount_dec = Decimal(str(amount))
    min_dec, max_dec = await _fiat_bounds(currency, data["filter_coin"], amount)
    if amount_dec < min_dec or (max_dec is not None and amount_dec > max_dec):
        return await message.answer(
            messages["error_deal_amount_limits"].format(
                _fmt_decimal(min_dec),
                _fmt_decimal(max_dec if max_dec is not None else min_dec),
                currency,
            )
        )

    async with fsm_data(state) as fsm:
        fsm["filter_amount"] = str(amount_dec)
    await state.set_state(None)
    await _show_offers(
        message,
        data["filter_coin"],
        data.get("filter_payment"),
        data.get("filter_side", "sell"),
        page=1,
        sort=data.get("filter_sort"),
        state=state,
    )


@router.callback_query(F.data.startswith("sellCoinsPage_"))
async def sell_coins_page(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    try:
        page = int(call.data.rsplit("_", 1)[-1])
    except ValueError:
        page = 1
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_sell"],
        reply_markup=await ikb.market_sell(user.lang_code, call.from_user.id, page),
    )


@router.callback_query(F.data.startswith("p2pPayPage_"))
async def sell_pay_page(call: types.CallbackQuery):
    # p2pPayPage_{side}_{coin}_{page}
    _prefix, side, coin, page = call.data.split("_", 3)
    user = await DExecute.select_user_all_info(call.from_user.id)
    p2p_currency = await DExecute.select_user_p2p_market(call.from_user.id)

    if p2p_currency is None:
        logger.warning(
            "sell_pay_page: no P2P market settings for user %s", call.from_user.id
        )
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    try:
        page_num = int(page)
    except ValueError:
        page_num = 1
    text_key = "select_payment_buy" if side == "buy" else "select_payment_sell"
    await call.message.edit_text(
        _messages["message"][user.lang_code][text_key].format(
            p2p_currency.currency_market
        ),
        reply_markup=await ikb.select_sell_payment_method_type(
            user.lang_code,
            p2p_currency.currency_market,
            coin,
            side=side,
            page=page_num,
        ),
    )
