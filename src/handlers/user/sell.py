import logging

from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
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


async def _show_offers(call, coin, payment_id, side, page=1):
    user = await DExecute.select_user_all_info(call.from_user.id)

    user_p2p_market = await DExecute.select_user_p2p_market(call.from_user.id)

    if user_p2p_market is None:
        logger.warning(
            "give_offers_users: no P2P market settings for user %s", call.from_user.id
        )
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    type_filter = "buy" if side == "sell" else "sell"
    offers = await DExecute.select_advertisement_user_method(
        coin, user_p2p_market.currency_market, str(payment_id), type_filter
    )
    visible = [o for o in (offers or []) if o.id_user != call.from_user.id]
    logger.debug(
        "deal offers for user %s side=%s: %s",
        call.from_user.id,
        side,
        len(visible),
    )

    lang_code = user.lang_code
    text_key = "offers_found_title" if visible else "no_offers_found"
    await call.message.edit_text(
        _messages["message"][lang_code][text_key],
        reply_markup=await ikb.offers_for_deal(
            lang_code,
            visible,
            side,
            page=page,
            page_base=f"offersPage_{coin}_{payment_id}_{side}",
        ),
    )


@router.callback_query(F.data.startswith("p2pTypePayments_"))
async def give_offers_users(call: types.CallbackQuery):
    call_data = call.data.split("_")
    side = call_data[3] if len(call_data) > 3 else "sell"
    await _show_offers(call, call_data[1], call_data[2], side)


@router.callback_query(F.data.startswith("offersPage_"))
async def offers_page(call: types.CallbackQuery):
    # offersPage_{coin}_{payment_id}_{side}_{page}
    _prefix, coin, payment_id, side, page = call.data.split("_", 4)
    try:
        page_num = int(page)
    except ValueError:
        page_num = 1
    await _show_offers(call, coin, payment_id, side, page=page_num)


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
