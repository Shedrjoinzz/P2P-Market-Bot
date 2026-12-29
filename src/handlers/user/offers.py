import html
import logging
from decimal import Decimal

from aiogram import F, exceptions, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import bot, get_bot_username, router
from src.database._common import _normalize_rate_type
from src.database.dbase import DExecute
from src.database.model import parse_payment_ids
from src.filters.filter import filter_decimal, fmt_fiat_rate
from src.handlers.keyboards import inline_keyboards as ikb
from src.states.state import (
    EditOfferLimit,
    EditOfferPayment,
    EditOfferPrice,
    EditOfferTime,
    EditOfferVolume,
)
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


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


def _fmt_premium(premium) -> str:
    try:
        value = Decimal(str(premium or 0))
    except Exception:
        value = Decimal("0")
    sign = "+" if value > 0 else ""
    return f"{sign}{format(value.normalize(), 'f')}"


@router.callback_query(F.data.startswith("myOffersPage_"))
async def my_offers(call: types.CallbackQuery):
    page = int(call.data.split("_")[1])
    user = await DExecute.select_user_all_info(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["offers_manager"],
        reply_markup=await ikb.offers(user.lang_code, call.from_user.id, page),
    )


@router.callback_query(F.data.startswith("resume_trades"))
async def resume_trades(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user = await DExecute.select_user_all_info(call.from_user.id)
    if user is None:
        await call.answer()
        return

    page = 1
    suffix = (call.data or "")[len("resume_trades") :]
    if suffix.startswith("_"):
        try:
            page = max(1, int(suffix[1:]))
        except ValueError:
            page = 1

    resumed = await DExecute.resume_user_trades(call.from_user.id)
    if not resumed:
        await call.answer(
            _messages["message"][user.lang_code]["resume_trades_none"],
            show_alert=True,
        )
        return

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["offers_manager"],
            reply_markup=await ikb.offers(user.lang_code, call.from_user.id, page),
        )
    except exceptions.TelegramBadRequest:
        logger.debug("Could not refresh offers after resume_trades", exc_info=True)
    await call.answer(
        _messages["message"][user.lang_code]["resume_trades_done"].format(count=resumed)
    )


@router.callback_query(
    F.data.startswith("BackFromEditOffer_"),
    StateFilter(
        EditOfferPrice, EditOfferVolume, EditOfferLimit, EditOfferPayment, EditOfferTime
    ),
)
@router.callback_query(F.data.startswith("EditOfferSave_"), StateFilter(EditOfferPrice))
@router.callback_query(F.data.startswith("openOfferEdit_"))
async def open_offer_edit(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await offer(call)


async def offer(call: types.CallbackQuery):
    call_status_offer = call.data.split("_")

    id_offer = int(call.data.split("_")[1])

    user = await DExecute.select_user_all_info(call.from_user.id)

    offer = await DExecute.select_offer(id_offer, call.from_user.id)

    if offer is None:
        return await call.answer(
            _messages["message"][user.lang_code]["offer_not_found"], show_alert=True
        )

    # Ads store payment ids as a JSON array ("[3, 7]"); legacy rows are
    # CSV. parse_payment_ids handles both — a naive split(",") turns
    # "[3]" into "[3]" (unparseable) and blanks the whole list.
    parsed_ids = parse_payment_ids(offer.payment_method)
    records = await DExecute.select_payments_by_ids(call.from_user.id, parsed_ids)

    label_pay = ""
    shown = 0
    for payment_id in parsed_ids:
        payment = records.get(payment_id)
        if payment is None:
            continue
        shown += 1
        method_label = html.escape(str(payment[3] or ""))
        masked = html.escape(str((payment[4] or "")[-4:]))
        label_pay += f"{shown}) {method_label} *{masked}\n"

    key_method_time = "time_min"
    if offer.amount_time == 1:
        key_method_time = "time_hour"
    label_time = _messages["button"][user.lang_code][key_method_time].format(
        offer.amount_time
    )

    status_offer = offer.advertisement

    json_key_method_active = "active_ad"

    page = call_status_offer[2]

    if len(call_status_offer) > 3:
        page = call_status_offer[3]
        if call_status_offer[2] == "True":
            status_offer = False

        if call_status_offer[2] == "False":
            status_offer = True

        await DExecute.update_status_offer(call.from_user.id, offer.id, status_offer)

    if status_offer == False:
        json_key_method_active = "deactive_ad"

    label_isActive_advertisement = _messages["message"][user.lang_code][
        json_key_method_active
    ]

    try:
        valume = await filter_decimal(offer.count)
    except ValueError:
        valume = str(offer.count)

    type_add_message = _messages["button"][user.lang_code][offer.type_add]
    bot_username = await get_bot_username(bot)

    messages = _messages["message"][user.lang_code]
    text = messages["offer_info"].format(
        offer.id,
        offer.id,
        type_add_message,
        offer.crypto,
        offer.currency,
        fmt_fiat_rate(offer.crypto_rates),
        offer.currency,
        valume,
        offer.crypto,
        _fmt_decimal(offer.limit_deals_min),
        offer.currency,
        _fmt_decimal(offer.limit_deals_max),
        offer.currency,
        label_pay,
        label_time,
        label_isActive_advertisement,
        bot_username=bot_username,
    )
    if _normalize_rate_type(getattr(offer, "rate_type", None)) == "floating":
        text += "\n" + messages["ad_card_floating_rate"].format(
            premium=_fmt_premium(getattr(offer, "rate_premium", None))
        )
    terms_text = getattr(offer, "terms", None)
    if terms_text:
        text += (
            f"\n{messages['ad_card_terms_label']}\n"
            f"<blockquote expandable>{html.escape(str(terms_text))}</blockquote>"
        )
    try:
        await call.message.edit_text(
            text,
            reply_markup=await ikb.view_offer(
                user.lang_code, status_offer, offer.id, page
            ),
        )
    except Exception:
        logger.debug("Could not update offer message", exc_info=True)
