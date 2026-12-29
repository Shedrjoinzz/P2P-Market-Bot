from decimal import Decimal

from aiogram.types import InlineKeyboardButton

from src.database._common import _effective_offer_rate
from src.database.dbase import DExecute
from src.filters.filter import crypto_rate_from_map, filter_decimal, fmt_fiat_rate
from src.handlers.keyboards._markup import _MarkupBuilder, nav_row, paginate
from src.system.message_system import _messages


def _fmt_number(value) -> str:
    """Compact button-friendly number: 3900027.00000000 -> '3900027',
    0.10000000 -> '0.1'. Raw Decimal str() keeps 8 decimal places and
    overflows inline buttons."""
    if value is None:
        return "—"
    dec = Decimal(str(value))
    if dec == 0:
        return "0"
    return format(dec.normalize(), "f")


_COIN_DISPLAY_NAMES = {
    "BTC": "Bitcoin (BTC)",
    "ETH": "Ethereum (ETH)",
    "USDT": "Tether (USDT)",
    "LTC": "Litecoin (LTC)",
    "GRAM": "Gram (GRAM)",
    "TON": "Gram (TON)",
}


def _coin_display_name(symbol) -> str:
    symbol = str(symbol or "").upper()
    return _COIN_DISPLAY_NAMES.get(symbol, symbol)


def _fmt_price(value) -> str:
    """Fiat rate as money: 6383.1 -> '6 383.10', 26.10926 -> '26.10'.

    Sub-unit rates keep significant precision (see fmt_fiat_rate).
    """
    return fmt_fiat_rate(value)


def _price_with_currency(value, currency) -> str:
    formatted = _fmt_price(value)
    if currency == "USD":
        return f"${formatted}"
    if currency == "RUB":
        return f"{formatted}₽"
    return f"{formatted} {currency}" if currency else formatted


def _compact_money(value) -> str:
    """500 -> '500', 3970 -> '3.97K', 2000 -> '2K' (button ranges)."""
    if value is None:
        return "—"
    dec = Decimal(str(value))
    if abs(dec) >= 1000:
        compact = (dec / 1000).quantize(Decimal("0.01"))
        return f"{format(compact.normalize(), 'f')}K"
    return _fmt_number(dec)


def _fmt_range(min_value, max_value) -> str:
    if max_value is None or Decimal(str(max_value)) == 0:
        return _compact_money(min_value)
    return f"{_compact_money(min_value)}-{_compact_money(max_value)}"


async def market_menu(lang_code, id_user):
    # Buy/Sell share the first row; row_width is reset to 1 below so
    # every following button gets its own row.
    inline_markup = _MarkupBuilder(row_width=2)
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_buy"], callback_data="buy"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_sell"], callback_data="sell"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_order"], callback_data="order_history"
    )

    select_ad = await DExecute.select_advertisement(id_user)
    _count = 0
    _activate = 0

    if select_ad:
        for ad in select_ad:
            # `advertisement` is the canonical published flag. The legacy
            # `status` flag lagged it on rows created before the sync fix
            # (a published ad counted as 0/1), so it must not gate the
            # active counter.
            if ad.advertisement:
                _activate += 1
            _count += 1

    my_offers = InlineKeyboardButton(
        text=_messages["button"][lang_code]["advertisement_market"].format(
            _activate, _count
        ),
        callback_data="myOffersPage_1",
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_offer"], callback_data="create_offer"
    )
    in5 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_payment"],
        callback_data="payment_currency",
    )
    in6 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_profile"], callback_data="p2p_profile"
    )
    in7 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="back_menu"
    )
    inline_markup.add(in1, in2)
    inline_markup.row_width = 1  # everything below gets its own row
    inline_markup.add(in3)
    # "My ads" is always in the menu (with active/total counts); the
    # list screen itself carries the create-advertisement button.
    inline_markup.add(my_offers)
    inline_markup.add(in5)
    inline_markup.add(in6)
    inline_markup.add(in7)
    return inline_markup.build()


async def market_payment_currency(lang_code, currency_market):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["currency_p2p_market"].format(
            currency_market
        ),
        callback_data="currency_market",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["method_payment"],
        callback_data="payment_method",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in1)
    inline_markup.add(in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def market_sell(lang_code, id_user, page=1):
    inline_markup = _MarkupBuilder()

    user_p2p_currency = await DExecute.select_user_p2p_market(id_user)

    crypto_listing = await DExecute.select_listing_crypto()
    # Sell screen lists buyers' ads: count only published buy ads in the
    # user's market currency, excluding their own (hidden in the list).
    ad_counts = await DExecute.select_crypto_ad_counts(
        currency=(user_p2p_currency.currency_market if user_p2p_currency else None),
        type_add="buy",
        exclude_user_id=id_user,
    )
    rates_map = {
        symbol: price
        for symbol, price in (await DExecute.select_all_crypto_rates() or [])
    }

    page_items, page, total_pages = paginate(crypto_listing, page)
    if user_p2p_currency:
        for cryptocurrency in page_items:
            crypto_rate = crypto_rate_from_map(
                cryptocurrency, user_p2p_currency.currency_market, rates_map
            )
            crypto_rate_and_currency_char = _price_with_currency(
                crypto_rate, user_p2p_currency.currency_market
            )

            in1 = InlineKeyboardButton(
                text=f"{_coin_display_name(cryptocurrency)} • {crypto_rate_and_currency_char} • {ad_counts.get(cryptocurrency, 0)}",
                callback_data=f"p2pSellType_{cryptocurrency}",
            )
            inline_markup.add(in1)

    row = nav_row(
        f"sellCoinsPage_{page - 1}" if page > 1 else None,
        f"sellCoinsPage_{page + 1}" if page < total_pages else None,
    )
    if row:
        inline_markup.rows.append(row)

    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in3)
    return inline_markup.build()


async def offers(lang_code, id_user, page_id):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_offer"], callback_data="create_offer"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["active_trades"],
        callback_data=f"resume_trades_{page_id}",
    )
    inline_markup.add(in1)
    inline_markup.add(in2)

    select_advertisement = await DExecute.select_advertisement(id_user)
    try:
        rates_map = {
            symbol: price
            for symbol, price in (await DExecute.select_all_crypto_rates() or [])
        }
    except Exception:
        rates_map = {}

    page = page_id
    per_page = 10
    start_index = (page - 1) * per_page
    end_index = start_index + per_page

    if select_advertisement:
        current_page_items = select_advertisement[start_index:end_index]

        for advertisement in current_page_items:

            crypto_rates = _price_with_currency(
                _effective_offer_rate(advertisement, rates_map),
                advertisement.currency,
            )
            volume = await filter_decimal(advertisement.count)

            symbol_status_offer = "🔘"

            if advertisement.advertisement:
                symbol_status_offer = "🟢"

            in3 = InlineKeyboardButton(
                text=f"{symbol_status_offer} {_messages['button'][lang_code][advertisement.type_add]} • {volume} • {advertisement.crypto} • {crypto_rates}",
                callback_data=f"openOfferEdit_{advertisement.id}_{page}",
            )
            inline_markup.add(in3)

        if page > 1:
            prev_button = InlineKeyboardButton(
                text=f"⬅️", callback_data=f"page:{page-1}"
            )
            inline_markup.add(prev_button)

        if end_index < len(select_advertisement):
            next_button = InlineKeyboardButton(
                text=f"➡️", callback_data=f"page:{page+1}"
            )
            inline_markup.add(next_button)

    in5 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in5)
    return inline_markup.build()


async def view_offer(lang_code, status_offer, id_offer, page):
    inline_markup = _MarkupBuilder(row_width=2)

    json_key_turn_offer_status = "turn_offer_off"

    if status_offer:
        json_key_turn_offer_status = "turn_offer_on"

    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code][json_key_turn_offer_status],
        callback_data=f"openOfferEdit_{id_offer}_{status_offer}_{page}",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["offer_edit_price_rate"],
        callback_data=f"offerEditPrice_{id_offer}_{page}",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["offer_edit_volume"],
        callback_data=f"offerEditVolume_{id_offer}_{page}",
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["offer_edit_limits"],
        callback_data=f"offerEditLimits_{id_offer}_{page}",
    )
    in5 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["offer_edit_payment_methods"],
        callback_data=f"offerEditPaymentMethods_{id_offer}_{page}",
    )
    in6 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["offer_edit_payment_time"],
        callback_data=f"offerEditPaymentTime_{id_offer}_{page}",
    )
    in7 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["offer_delete"],
        callback_data=f"offerDelete_{id_offer}_{page}",
    )
    in8 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"myOffersPage_{page}",
    )
    inline_markup.add(in1)
    inline_markup.add(in2)
    if status_offer == False:
        inline_markup.insert(in3)
    inline_markup.insert(in4)
    inline_markup.insert(in5)
    inline_markup.insert(in6)
    inline_markup.add(in7)
    inline_markup.add(in8)
    return inline_markup.build()


async def market_buy(lang_code, id_user, page=1):
    inline_markup = _MarkupBuilder()

    user_p2p_currency = await DExecute.select_user_p2p_market(id_user)

    crypto_listing = await DExecute.select_listing_crypto()
    # Buy screen lists sellers' ads: count only published sell ads in the
    # user's market currency, excluding their own (hidden in the list).
    ad_counts = await DExecute.select_crypto_ad_counts(
        currency=(user_p2p_currency.currency_market if user_p2p_currency else None),
        type_add="sell",
        exclude_user_id=id_user,
    )
    rates_map = {
        symbol: price
        for symbol, price in (await DExecute.select_all_crypto_rates() or [])
    }

    page_items, page, total_pages = paginate(crypto_listing, page)
    if user_p2p_currency:
        for cryptocurrency in page_items:
            crypto_rate = crypto_rate_from_map(
                cryptocurrency, user_p2p_currency.currency_market, rates_map
            )
            crypto_rate_and_currency_char = _price_with_currency(
                crypto_rate, user_p2p_currency.currency_market
            )

            in1 = InlineKeyboardButton(
                text=f"{_coin_display_name(cryptocurrency)} • {crypto_rate_and_currency_char} • {ad_counts.get(cryptocurrency, 0)}",
                callback_data=f"p2pBuyType_{cryptocurrency}",
            )
            inline_markup.add(in1)

    row = nav_row(
        f"buyCoinsPage_{page - 1}" if page > 1 else None,
        f"buyCoinsPage_{page + 1}" if page < total_pages else None,
    )
    if row:
        inline_markup.rows.append(row)

    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in3)
    return inline_markup.build()


async def offers_for_deal(
    lang_code,
    offers,
    side,
    page=1,
    page_base=None,
    coin=None,
    payment_id=None,
    sort="price_asc",
    filter_amount=None,
    seller_names=None,
):
    inline_markup = _MarkupBuilder()
    buttons = _messages["button"][lang_code]
    page_items, page, total_pages = paginate(offers, page)
    currency = getattr(page_items[0], "currency", None) if page_items else None
    try:
        rates_map = {
            symbol: price
            for symbol, price in (await DExecute.select_all_crypto_rates() or [])
        }
    except Exception:
        rates_map = {}

    if filter_amount is not None:
        inline_markup.add(
            InlineKeyboardButton(
                text=buttons["filter_reset"], callback_data="offersResetFilter"
            )
        )

    for offer in page_items:
        name = (
            (seller_names or {}).get(getattr(offer, "id_user", None)) or f"#{offer.id}"
        ).lstrip("@")
        callback = (
            f"viewOffer_{offer.id}_{payment_id}_{side}_{sort}_{page}"
            if payment_id
            else f"viewOffer_{offer.id}"
        )
        in1 = InlineKeyboardButton(
            text=f"{name} • {_price_with_currency(_effective_offer_rate(offer, rates_map), getattr(offer, 'currency', None))} • {_fmt_range(getattr(offer, 'limit_deals_min', None), getattr(offer, 'limit_deals_max', None))}",
            callback_data=callback,
        )
        inline_markup.add(in1)

    if page_base:
        row = nav_row(
            f"{page_base}_{page - 1}" if page > 1 else None,
            f"{page_base}_{page + 1}" if page < total_pages else None,
        )
        if row:
            inline_markup.rows.append(row)

    if coin and payment_id:
        modes = ["price_asc", "price_desc", "new"]
        next_sort = (
            modes[(modes.index(sort) + 1) % len(modes)] if sort in modes else modes[0]
        )
        inline_markup.add(
            InlineKeyboardButton(
                text=buttons["sort_offers"],
                callback_data=f"offersPage_{coin}_{payment_id}_{side}_{next_sort}_1",
            )
        )
        if filter_amount is not None:
            filter_text = buttons["filter_amount_button"].format(
                _fmt_price(filter_amount), currency or ""
            )
        else:
            filter_text = buttons["filter_amount"]
        inline_markup.add(
            InlineKeyboardButton(text=filter_text, callback_data="offersFilter")
        )

    back_callback = (
        f"p2p{'Buy' if side == 'buy' else 'Sell'}Type_{coin}" if coin else side
    )
    in2 = InlineKeyboardButton(text=buttons["back"], callback_data=back_callback)
    inline_markup.add(in2)
    return inline_markup.build()
