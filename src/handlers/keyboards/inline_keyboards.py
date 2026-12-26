from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from src.filters.filter import crypto_rate_from_map, filter_decimal
from src.system.message_system import _messages

_WITHDRAW_NETWORKS = {"USDT": ("TRON", "ETH")}


def withdraw_network_label(coin: str, network: str) -> str:
    if coin == "USDT" and network == "TRON":
        return "TRON (TRC-20)"
    if coin == "USDT" and network == "ETH":
        return "Ethereum (ERC-20)"
    return network


def withdraw_coins_keyboard(lang_code: str):
    builder = _MarkupBuilder()
    for coin in ("BTC", "USDT", "ETH"):
        builder.add(
            InlineKeyboardButton(text=coin, callback_data=f"withdraw_coin_{coin}")
        )
    return builder.build()


def withdraw_networks_keyboard(coin: str, lang_code: str):
    builder = _MarkupBuilder()
    for network in _WITHDRAW_NETWORKS.get(coin, ()):
        builder.add(
            InlineKeyboardButton(
                text=withdraw_network_label(coin, network),
                callback_data=f"withdraw_net_{coin}_{network}",
            )
        )
    return builder.build()


class _MarkupBuilder:
    """Collects buttons with aiogram 2 ``add``/``insert`` packing semantics.

    aiogram 3 ``InlineKeyboardMarkup`` only accepts a ready-made
    ``inline_keyboard`` grid (no ``row_width``/``add``/``insert``).
    This builder reproduces the v2 layout exactly: buttons flow into
    the last row while it has fewer than ``row_width`` buttons, then a
    new row starts. Call ``.build()`` to get the markup.
    """

    def __init__(self, row_width: int = 1):
        self.row_width = row_width
        self.rows: list[list] = []

    def _push(self, button):
        if not self.rows or len(self.rows[-1]) >= self.row_width:
            self.rows.append([])
        self.rows[-1].append(button)
        return self

    def add(self, *buttons):
        for button in buttons:
            self._push(button)
        return self

    def insert(self, button):
        return self._push(button)

    def build(self):
        return InlineKeyboardMarkup(inline_keyboard=self.rows)


async def main_menu(lang_code):
    inline_markup = _MarkupBuilder()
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
async def market_menu(lang_code, datapro, id_user):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_buy"], callback_data="buy"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_sell"], callback_data="sell"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_order"], callback_data="order_history"
    )

    select_ad = await datapro.processing_select_advertisement(id_user)
    _count = 0
    _activate = 0

    if select_ad:
        for ad in select_ad:
            if ad.advertisement and ad.status:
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
    inline_markup.add(in3)

    if _count:
        inline_markup.add(my_offers)

    if _count == 0:
        inline_markup.add(in4)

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


async def crypto_deposit(lang_code, datapro):
    inline_markup = _MarkupBuilder()
    for cryptocurrency in await datapro.processing_select_listing_crypto():
        in1 = InlineKeyboardButton(
            text=str(cryptocurrency), callback_data=f"deposit_{cryptocurrency}"
        )
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="back_menu"
    )
    inline_markup.add(in2)
    return inline_markup.build()


def deposit_network_label(coin: str, network: str) -> str:
    """Human label for a deposit route, e.g. USDT on Ethereum."""
    labels = {
        ("BTC", "BTC"): "Bitcoin",
        ("USDT", "TRON"): "TRON (TRC-20)",
        ("USDT", "ETH"): "Ethereum (ERC-20)",
        ("ETH", "ETH"): "Ethereum",
    }
    return labels.get((coin, network), network)


async def select_deposit_network(lang_code, coin, networks):
    """Network picker for coins depositable on several chains."""
    inline_markup = _MarkupBuilder()
    for network in networks:
        inline_markup.add(
            InlineKeyboardButton(
                text=deposit_network_label(coin, network),
                callback_data=f"depositNet_{coin}_{network}",
            )
        )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="deposit"
        )
    )
    return inline_markup.build()


async def selection_wallet(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["deposit"], callback_data="deposit"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["withdraw"], callback_data="withdraw_"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="back_menu"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def selection_network(lang_code, network: list):
    inline_markup = _MarkupBuilder()
    for net in network:
        in1 = InlineKeyboardButton(text=net, callback_data=f"network_{net}")
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="deposit_"
    )
    inline_markup.add(in2)
    return inline_markup.build()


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


async def select_create_advertisement_type(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_buy"],
        callback_data="createAdvertisement_buy",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_sell"],
        callback_data="createAdvertisement_sell",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def select_create_advertisement_cryptocurrency(lang_code, datapro, _type):
    inline_markup = _MarkupBuilder(row_width=4)
    crypto_listing = await datapro.processing_select_listing_crypto()
    for cryptocurrency in crypto_listing:
        in1 = InlineKeyboardButton(
            text=str(cryptocurrency),
            callback_data=f"selectAdvertisementCryptocurrency_{cryptocurrency}_{_type}",
        )
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_markup.add(in2)
    return inline_markup.build()


async def select_create_advertisement_currency(lang_code, _type):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text="RUB", callback_data="selectAdvertisementCurrency_rub"
    )
    in2 = InlineKeyboardButton(
        text="USD", callback_data="selectAdvertisementCurrency_usd"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def select_create_advertisement_currency_rate(lang_code, select_fixed):
    title_fixed_select = _messages["button"][lang_code]["currency_ad_rate"]
    if select_fixed:
        title_fixed_select = f"• {_messages['button'][lang_code]['currency_ad_rate']} •"

    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=title_fixed_select, callback_data="crypto_rate_fixed"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["continue"], callback_data="continue"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_markup.add(in1)
    inline_markup.add(in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def advertisement_amount_user_max(lang_code, amount, crypto, _type="sell"):
    inline_matkup = _MarkupBuilder()

    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["message_max_amount_ad_user"].format(
            amount, crypto
        ),
        callback_data=f"{_type}AmountAdvertisement_max",
    )
    if _type == "sell":
        inline_matkup.add(in1)

    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_matkup.add(in2)
    return inline_matkup.build()


async def advertisement_limit(lang_code, min_limit, user_limit, max_limit):
    inline_keyboard = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=f"{min_limit}-{user_limit:.2f}",
        callback_data=f"advertisementLimit_{min_limit}_{user_limit}",
    )
    in2 = InlineKeyboardButton(
        text=f"{min_limit}-{max_limit}",
        callback_data=f"advertisementLimit_{min_limit}_{max_limit}",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_keyboard.add(in1)
    inline_keyboard.add(in2)
    inline_keyboard.add(in3)
    return inline_keyboard.build()


async def advertisement_add_payment(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["add_new_payment"],
        callback_data="payment_method",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="create_offer"
    )
    inline_markup.add(in1)
    inline_markup.add(in2)
    return inline_markup.build()


async def select_payments_admin(lang_code, currency, datapro):
    inline_markup = _MarkupBuilder()
    payments = await datapro.processing_select_payments()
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


async def select_all_payment_user(lang_code, datapro, id_user):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["add_new_payment"],
        callback_data="add_payment_method",
    )
    inline_markup.add(in1)

    numeb = await datapro.processing_select_payments_method(id_user, _all=False)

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


async def select_advertisement_payment(
    lang_code, datapro, id_user, payment_id, currency
):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["add_new_payment"],
        callback_data="add_payment_method_state",
    )
    inline_markup.add(in1)

    numeb = await datapro.processing_select_payments_method(id_user, _all=False)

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


async def select_timer_deals(lang_code, _timer):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["time_min"].format("15"),
        callback_data="timerDeals_15",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["time_min"].format("30"),
        callback_data="timerDeals_30",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["time_hour"].format("1"),
        callback_data="timerDeals_1",
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["continue"],
        callback_data="continue_timer_deals",
    )
    in5 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )

    if _timer == in1.callback_data:
        in1.text = f"• {in1.text} •"

    if _timer == in2.callback_data:
        in2.text = f"• {in2.text} •"

    if _timer == in3.callback_data:
        in3.text = f"• {in3.text} •"

    inline_markup.add(in1, in2, in3)
    inline_markup.add(in4)
    inline_markup.add(in5)
    return inline_markup.build()


async def create_offer_user(lang_code):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_offer"],
        callback_data="create_p2p_offer_user",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_markup.add(in1)
    inline_markup.add(in2)
    return inline_markup.build()


async def market_sell(lang_code, datapro, id_user):
    inline_markup = _MarkupBuilder(row_width=4)

    user_p2p_currency = await datapro.processing_select_user_p2p_market(id_user)

    crypto_listing = await datapro.processing_select_listing_crypto()
    ad_counts = await datapro.processing_select_crypto_ad_counts()
    rates_map = {
        symbol: price
        for symbol, price in (await datapro.processing_select_all_currency() or [])
    }

    if user_p2p_currency:
        for cryptocurrency in crypto_listing:
            crypto_rate = crypto_rate_from_map(
                cryptocurrency, user_p2p_currency.currency_market, rates_map
            )
            crypto_rate_and_currency_char = f"{crypto_rate}"

            if user_p2p_currency.currency_market == "USD":
                crypto_rate_and_currency_char = f"${crypto_rate_and_currency_char}"

            if user_p2p_currency.currency_market == "RUB":
                crypto_rate_and_currency_char = f"{crypto_rate_and_currency_char}₽"

            in1 = InlineKeyboardButton(
                text=f"{cryptocurrency} • {crypto_rate_and_currency_char} • {ad_counts.get(cryptocurrency, 0)}",
                callback_data=f"p2pSellType_{cryptocurrency}",
            )
            inline_markup.add(in1)

    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in3)
    return inline_markup.build()


async def offers(lang_code, datapro, id_user, page_id):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["p2p_offer"], callback_data="create_offer"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["active_trades"],
        callback_data="resume_trades",
    )
    inline_markup.add(in1)
    inline_markup.add(in2)

    select_advertisement = await datapro.processing_select_advertisement(id_user)

    page = page_id
    per_page = 5
    start_index = (page - 1) * per_page
    end_index = start_index + per_page

    crypto_rates = ""

    if select_advertisement:
        current_page_items = select_advertisement[start_index:end_index]

        for advertisement in current_page_items:

            if advertisement.currency == "USD":
                crypto_rates = f"${advertisement.crypto_rates}"

            if advertisement.currency == "RUB":
                crypto_rates = f"{advertisement.crypto_rates}₽"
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


async def edit_offer_crypto_rate(lang_code, select_fixed, id_offer, page):
    title_fixed_select = _messages["button"][lang_code]["currency_ad_rate"]
    if select_fixed:
        title_fixed_select = f"• {_messages['button'][lang_code]['currency_ad_rate']} •"

    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=title_fixed_select, callback_data=f"newCryptoRateFixed_{id_offer}_{page}"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["save_edit"],
        callback_data=f"saveEditPrice_{id_offer}_{page}",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"BackFromEditOffer_{id_offer}_{page}",
    )
    inline_markup.add(in1)
    inline_markup.add(in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def edit_offer_amount_user_max(
    lang_code, amount, crypto, id_offer, page, _type="sell"
):
    inline_matkup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["message_max_amount_ad_user"].format(
            amount, crypto
        ),
        callback_data=f"{_type}AmountAdvertisementMax_{id_offer}_{page}",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"BackFromEditOffer_{id_offer}_{page}",
    )
    if _type == "sell":
        inline_matkup.add(in1)
    inline_matkup.add(in2)
    return inline_matkup.build()


async def back_to_offer(lang_code, id_offer, page):
    inline_matkup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"BackFromEditOffer_{id_offer}_{page}",
    )
    inline_matkup.add(in1)
    return inline_matkup.build()


async def edit_offer_limit(lang_code, min_limit, user_limit, max_limit, id_offer, page):
    inline_keyboard = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=f"{min_limit}-{user_limit:.2f}",
        callback_data=f"EditOfferLimit_{min_limit}_{user_limit}",
    )
    in2 = InlineKeyboardButton(
        text=f"{min_limit}-{max_limit}",
        callback_data=f"EditOfferLimit_{min_limit}_{max_limit}",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"BackFromEditOffer_{id_offer}_{page}",
    )
    inline_keyboard.add(in1)
    inline_keyboard.add(in2)
    inline_keyboard.add(in3)
    return inline_keyboard.build()


async def edit_offer_payment(
    lang_code, id_user, currency, payment_id, datapro, id_offer, page
):
    inline_markup = _MarkupBuilder()

    numeb = await datapro.processing_select_payments_method(id_user, _all=False)

    for i in numeb:
        if i[0].payment_currency == currency:
            account_number = "*" + i[0].payment_data[-4:]
            if not i[0].payment_title is None:
                account_number = "- " + i[0].payment_title

            in1 = InlineKeyboardButton(
                text=f"{i[0].payment_method} {account_number}",
                callback_data=f"editOfferPayment_{i[0].id}",
            )
            for pay_id in payment_id:
                if in1.callback_data == f"editOfferPayment_{pay_id}":
                    in1.text = f"• {in1.text} •"
                else:
                    in1.text = f"{in1.text}"

            inline_markup.add(in1)

    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["save_edit"],
        callback_data=f"saveEditOfferPayment_{id_offer}_{page}",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"BackFromEditOffer_{id_offer}_{page}",
    )
    inline_markup.add(in2)
    inline_markup.add(in3)
    return inline_markup.build()


async def edit_offer_time(lang_code, _timer, id_offer, page):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["time_min"].format("15"),
        callback_data=f"newTimerDeals_15",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["time_min"].format("30"),
        callback_data=f"newTimerDeals_30",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["time_hour"].format("1"),
        callback_data=f"newTimerDeals_1",
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["save_edit"],
        callback_data=f"saveEditOfferTime_{id_offer}_{page}",
    )
    in5 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"BackFromEditOffer_{id_offer}_{page}",
    )

    if _timer == in1.callback_data:
        in1.text = f"• {in1.text} •"

    if _timer == in2.callback_data:
        in2.text = f"• {in2.text} •"

    if _timer == in3.callback_data:
        in3.text = f"• {in3.text} •"

    inline_markup.add(in1, in2, in3)
    inline_markup.add(in4)
    inline_markup.add(in5)
    return inline_markup.build()


async def delete_offer(lang_code, id_offer, page):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["yes"],
        callback_data=f"offerDeleteYes_{id_offer}_{page}",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["no"],
        callback_data=f"offerDeleteNo_{id_offer}_{page}",
    )
    inline_markup.add(in1)
    inline_markup.add(in2)
    return inline_markup.build()


async def select_sell_payment_method_type(
    lang_code, type_p2p_char, datapro, call_prev_data, side="sell"
):
    inline_markup = _MarkupBuilder()
    pay = await datapro.processing_select_payments()

    _index = 0
    if lang_code == "ru":
        _index = 1

    for i in pay:
        if type_p2p_char in i[0].currency:
            in1 = InlineKeyboardButton(
                text=i[0].name.split("_")[_index],
                callback_data=f"p2pTypePayments_{call_prev_data}_{i[0].id}_{side}",
            )
            inline_markup.add(in1)

    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data=side
    )
    inline_markup.add(in2)

    return inline_markup.build()


async def market_buy(lang_code, datapro, id_user):
    inline_markup = _MarkupBuilder(row_width=4)

    user_p2p_currency = await datapro.processing_select_user_p2p_market(id_user)

    crypto_listing = await datapro.processing_select_listing_crypto()
    ad_counts = await datapro.processing_select_crypto_ad_counts()
    rates_map = {
        symbol: price
        for symbol, price in (await datapro.processing_select_all_currency() or [])
    }

    if user_p2p_currency:
        for cryptocurrency in crypto_listing:
            crypto_rate = crypto_rate_from_map(
                cryptocurrency, user_p2p_currency.currency_market, rates_map
            )
            crypto_rate_and_currency_char = f"{crypto_rate}"

            if user_p2p_currency.currency_market == "USD":
                crypto_rate_and_currency_char = f"${crypto_rate_and_currency_char}"

            if user_p2p_currency.currency_market == "RUB":
                crypto_rate_and_currency_char = f"{crypto_rate_and_currency_char}₽"

            in1 = InlineKeyboardButton(
                text=f"{cryptocurrency} • {crypto_rate_and_currency_char} • {ad_counts.get(cryptocurrency, 0)}",
                callback_data=f"p2pBuyType_{cryptocurrency}",
            )
            inline_markup.add(in1)

    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in3)
    return inline_markup.build()


async def offers_for_deal(lang_code, offers, side):
    inline_markup = _MarkupBuilder()
    for offer in offers:
        in1 = InlineKeyboardButton(
            text=f"{offer.crypto} • {offer.crypto_rates} • {offer.count}",
            callback_data=f"viewOffer_{offer.id}",
        )
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data=side
    )
    inline_markup.add(in2)
    return inline_markup.build()


async def deal_offer_view(lang_code, offer_id):
    inline_markup = _MarkupBuilder(row_width=2)
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["accept_offer"],
        callback_data=f"acceptOffer_{offer_id}",
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
    )
    inline_markup.add(in1, in2)
    return inline_markup.build()


async def deal_payment_keyboard(lang_code, records):
    inline_markup = _MarkupBuilder()
    for payment_id, label in records:
        in1 = InlineKeyboardButton(
            text=label, callback_data=f"dealPayment_{payment_id}"
        )
        inline_markup.add(in1)
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="market"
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


async def order_view(lang_code, order, role):
    inline_markup = _MarkupBuilder(row_width=2)
    buttons = _messages["button"][lang_code]
    if order.status == "created":
        if role == "buyer":
            inline_markup.add(
                InlineKeyboardButton(
                    text=buttons["i_paid"],
                    callback_data=f"confirmPayment_{order.id}",
                )
            )
        inline_markup.add(
            InlineKeyboardButton(
                text=buttons["cancel_deal"],
                callback_data=f"cancelOrder_{order.id}",
            )
        )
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
    inline_markup.add(
        InlineKeyboardButton(text=buttons["p2p_order"], callback_data="order_history")
    )
    return inline_markup.build()
