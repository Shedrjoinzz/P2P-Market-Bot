from aiogram import F, types

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@router.callback_query(F.data == "wallet")
async def call_wallet(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    rates = {
        symbol: price
        for symbol, price in (await datapro.processing_select_all_currency() or [])
    }
    balances = await datapro.processing_select_crypto_balances(call.from_user.id)

    if balances is None:
        return await call.message.edit_text(
            _messages["message"][user.lang_code]["wallet"].format(
                _messages["message"][user.lang_code]["none_balances"]
            ),
            reply_markup=await ikb.selection_wallet(user.lang_code),
        )

    currency = user.currency.upper()
    quote = "USDT" if currency == "USD" else currency
    rows = ""
    usdt_balance = None

    for balance in balances:
        coin = balance[0]
        amount = balance[1]
        if currency == "USD" and coin == "USDT":
            usdt_balance = balance
            continue
        price = rates.get(f"{coin}{quote}")
        if price is None:
            continue
        if currency == "RUB":
            rows += f"· <b>{coin}:</b> {amount:.8f} ({float(amount) * float(price):.2f}₽)\n\n"
        elif currency == "USD":
            rows += f"· <b>{coin}:</b> {amount:.8f} (${float(amount) * float(price):.2f})\n\n"

    if usdt_balance:
        rows += f"· <b>{usdt_balance[0]}:</b> {usdt_balance[1]:.8f} (${float(usdt_balance[1]):.2f})\n\n"

    await call.message.edit_text(
        _messages["message"][user.lang_code]["wallet"].format(rows),
        reply_markup=await ikb.selection_wallet(user.lang_code),
    )
