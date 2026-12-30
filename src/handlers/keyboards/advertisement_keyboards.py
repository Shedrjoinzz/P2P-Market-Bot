from aiogram.types import InlineKeyboardButton

from src.database.dbase import DExecute
from src.handlers.keyboards._markup import _MarkupBuilder
from src.system.message_system import _messages


async def select_create_advertisement_type(lang_code):
    inline_markup = _MarkupBuilder(row_width=2)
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
    inline_markup.row_width = 1
    inline_markup.add(in3)
    return inline_markup.build()


async def select_create_advertisement_cryptocurrency(lang_code, _type):
    inline_markup = _MarkupBuilder(row_width=4)
    crypto_listing = await DExecute.select_listing_crypto()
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
    # Cancel always gets its own full-width row below the 4-column
    # coin grid, however many coins are listed.
    inline_markup.row_width = 1
    inline_markup.add(in2)
    return inline_markup.build()


async def select_create_advertisement_currency(lang_code, _type):
    inline_markup = _MarkupBuilder(row_width=2)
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
    inline_markup.row_width = 1
    inline_markup.add(in3)
    return inline_markup.build()


async def select_create_advertisement_currency_rate(lang_code, rate_type="fixed"):
    rate_type = str(rate_type or "fixed").strip().lower()
    title_fixed_select = _messages["button"][lang_code]["currency_ad_rate"]
    title_floating_select = _messages["button"][lang_code]["currency_ad_rate_floating"]
    if rate_type == "floating":
        title_floating_select = f"• {title_floating_select} •"
    else:
        title_fixed_select = f"• {title_fixed_select} •"

    # Fixed/Floating sit opposite each other in one row; the rest
    # keeps one button per row below them.
    inline_markup = _MarkupBuilder(row_width=2)
    in1 = InlineKeyboardButton(
        text=title_fixed_select, callback_data="crypto_rate_fixed"
    )
    in2 = InlineKeyboardButton(
        text=title_floating_select, callback_data="crypto_rate_floating"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["continue"], callback_data="continue"
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["cancel_state"],
        callback_data="Advertisement_cancel",
    )
    inline_markup.add(in1, in2)
    inline_markup.row_width = 1
    inline_markup.add(in3)
    inline_markup.add(in4)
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


async def select_timer_deals(lang_code, _timer):
    inline_markup = _MarkupBuilder(row_width=3)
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
    inline_markup.row_width = 1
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


async def edit_offer_crypto_rate(lang_code, rate_type, id_offer, page):
    rate_type = str(rate_type or "fixed").strip().lower()
    title_fixed_select = _messages["button"][lang_code]["currency_ad_rate"]
    title_floating_select = _messages["button"][lang_code]["currency_ad_rate_floating"]
    if rate_type == "floating":
        title_floating_select = f"• {title_floating_select} •"
    else:
        title_fixed_select = f"• {title_fixed_select} •"

    inline_markup = _MarkupBuilder(row_width=2)
    in1 = InlineKeyboardButton(
        text=title_fixed_select, callback_data=f"newCryptoRateFixed_{id_offer}_{page}"
    )
    in2 = InlineKeyboardButton(
        text=title_floating_select,
        callback_data=f"newCryptoRateFloating_{id_offer}_{page}",
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["save_edit"],
        callback_data=f"saveEditPrice_{id_offer}_{page}",
    )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"],
        callback_data=f"BackFromEditOffer_{id_offer}_{page}",
    )
    inline_markup.add(in1, in2)
    inline_markup.row_width = 1
    inline_markup.add(in3)
    inline_markup.add(in4)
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


async def edit_offer_payment(lang_code, id_user, currency, payment_id, id_offer, page):
    inline_markup = _MarkupBuilder()

    numeb = await DExecute.select_payments_method(id_user, _all=False)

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
    inline_markup = _MarkupBuilder(row_width=3)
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
    inline_markup.row_width = 1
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
