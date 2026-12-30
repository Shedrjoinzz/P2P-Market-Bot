"""Admin panel: inline-button hub over coin listing, the payment-methods
catalogue, ad limits, disputes, wallet addresses and broadcasts.

Opened with /admin (ADMIN_IDS only; everyone else is silently ignored,
matching the other admin commands). All panel callbacks carry the "ap_"
prefix so they never collide with user-facing handlers.
"""

import asyncio
import html
import logging
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from types import SimpleNamespace

import aiohttp
from aiogram import F, exceptions, types
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from loader import router
from src.database.dbase import DExecute
from src.database.notification_settings_repo import (
    NOTIFICATION_MARKETING,
    NOTIFICATION_NEWS,
)
from src.filters.filter import coin_price_in_fiat, fmt_money_2dp
from src.handlers.user.admin import (
    _disputes_view,
    _is_admin,
    _lang_code_for,
    _parse_symbol,
)
from src.settings.config import WITHDRAW_DECIMALS, WITHDRAW_FEES
from src.states.state import fsm_data
from src.system import (
    chain_signing,
    coin_registry,
    hot_balances,
    sweep_worker,
    wallet_hd,
    withdrawal_worker,
)
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


class AdminPanel(StatesGroup):
    add_coin = State()
    pay_name_en = State()
    pay_name_ru = State()
    pay_type_en = State()
    pay_type_ru = State()
    limit_buy = State()
    limit_sell = State()
    broadcast_text = State()
    broadcast_confirm = State()
    fee_value = State()
    hot_min_value = State()
    sweep_interval_value = State()
    payout_address = State()
    payout_amount = State()
    payout_confirm = State()


def _msgs(lang_code: str) -> dict:
    return _messages["message"][lang_code]


def _btns(lang_code: str) -> dict:
    return _messages["button"][lang_code]


def _btn(text: str, callback_data: str) -> types.InlineKeyboardButton:
    return types.InlineKeyboardButton(text=text, callback_data=callback_data)


def _markup(rows: list) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(inline_keyboard=rows)


def _back_row(lang_code: str) -> list:
    return [_btn(_btns(lang_code)["back"], "ap_home")]


def _cancel_markup(lang_code: str) -> types.InlineKeyboardMarkup:
    return _markup([[_btn(_btns(lang_code)["admin_btn_cancel"], "ap_cancel")]])


def _local_part(stored: str, lang_code: str) -> str:
    """Catalogue name/type are stored as 'en_ru'; show the admin's part."""
    parts = (stored or "").split("_")
    if lang_code == "ru" and len(parts) > 1:
        return parts[1]
    return parts[0]


async def _guard(call: types.CallbackQuery) -> str | None:
    """Return the admin's language, or None (with an alert) if not admin."""
    if not _is_admin(call.from_user.id):
        await call.answer(_msgs("en")["admin_panel_denied"], show_alert=True)
        return None
    return await _lang_code_for(call.from_user.id)


async def _guard_message(message: types.Message) -> str | None:
    if not _is_admin(message.from_user.id):
        return None
    return await _lang_code_for(message.from_user.id)


async def _render(call: types.CallbackQuery, text: str, markup) -> None:
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except exceptions.TelegramAPIError:
        logger.debug("Admin panel re-render failed", exc_info=True)


# ---------------------------------------------------------------- views


async def _home_view(lang_code: str):
    buttons = _btns(lang_code)
    rows = [
        [
            _btn(buttons["admin_btn_stats"], "ap_stats"),
            _btn(buttons["admin_btn_coins"], "ap_coins"),
        ],
        [
            _btn(buttons["admin_btn_payments"], "ap_pays"),
            _btn(buttons["admin_btn_limits"], "ap_limits"),
        ],
        [
            _btn(buttons["admin_btn_disputes"], "ap_disputes"),
            _btn(buttons["admin_btn_wallets"], "ap_wallets"),
        ],
        [_btn(buttons["admin_btn_broadcast"], "ap_broadcast")],
        [
            _btn(buttons["admin_btn_settings"], "ap_settings"),
            _btn(buttons["admin_btn_withdrawals"], "ap_withdrawals"),
        ],
    ]
    return _msgs(lang_code)["admin_panel_title"], _markup(rows)


async def _stats_view(lang_code: str):
    stats = await DExecute.select_admin_stats()
    return _msgs(lang_code)["admin_panel_stats"].format(**stats), _markup(
        [_back_row(lang_code)]
    )


async def _coins_view(lang_code: str):
    messages = _msgs(lang_code)
    rows = await DExecute.select_all_listing_crypto()
    buttons = []
    if rows:
        lines = [
            f"{'✅' if row.status else '⏸'} <b>{row.name}</b> ({row.date})"
            for row in rows
        ]
        text = messages["admin_coins_title"] + "\n\n" + "\n".join(lines)
        for row in rows:
            sign = "✅" if row.status else "⏸"
            buttons.append([_btn(f"{sign} {row.name}", f"ap_coin_toggle_{row.name}")])
    else:
        text = messages["admin_coins_empty"]
    buttons.append([_btn(_btns(lang_code)["admin_btn_add_coin"], "ap_coin_add")])
    buttons.append(_back_row(lang_code))
    return text, _markup(buttons)


async def _payments_view(lang_code: str):
    messages = _msgs(lang_code)
    rows = await DExecute.select_payments()
    buttons = []
    for payment in rows:
        row = payment[0]
        display = _local_part(row.name, lang_code)
        buttons.append(
            [
                _btn(f"{display} ({row.currency})", "ap_pays"),
                _btn("🗑", f"ap_pay_del_{row.id}"),
            ]
        )
    buttons.append([_btn(_btns(lang_code)["admin_btn_add_pay"], "ap_pay_add")])
    buttons.append(_back_row(lang_code))
    text = messages["admin_payments_title"].format(count=len(rows))
    return text, _markup(buttons)


async def _limits_view(lang_code: str):
    messages = _msgs(lang_code)
    rows = await DExecute.select_all_limitations()
    if rows:
        lines_text = "\n".join(
            f"• <b>{name}</b>: buy ≤ {buy}, sell ≤ {sell}" for name, buy, sell in rows
        )
        text = messages["admin_limits_title"].format(lines=lines_text)
    else:
        text = messages["admin_limits_empty"]
    buttons = []
    for name, _buy, _sell in rows:
        buttons.append(
            [
                _btn(str(name), "ap_limits"),
                _btn("🗑", f"ap_limit_del_{name}"),
            ]
        )
    buttons.append([_btn(_btns(lang_code)["admin_btn_set_limit"], "ap_limit_add")])
    buttons.append(_back_row(lang_code))
    return text, _markup(buttons)


async def _wallets_view(lang_code: str):
    """Hot wallets list: one button per network with its live balance."""
    messages = _msgs(lang_code)
    wallet = wallet_hd.get_wallet()
    if wallet is None:
        key = (
            "admin_wallet_invalid"
            if wallet_hd.wallet_status() == wallet_hd.WALLET_INVALID
            else "admin_wallet_not_configured"
        )
        return messages[key], _markup([_back_row(lang_code)])
    async with aiohttp.ClientSession() as session:
        balances = await hot_balances.get_all_hot_balances(session, wallet)
    rows = []
    for network in hot_balances.HOT_NETWORKS:
        balance = balances.get(network)
        threshold = await DExecute.get_hot_min_balance(network)
        low = (
            balance is not None
            and threshold is not None
            and balance["native"] < threshold
        )
        coins = ", ".join(hot_balances.HOT_NETWORK_COINS[network])
        if balance is None:
            amount = "—"
        else:
            amount = f"{_fmt_num(balance['native'])} {balance['native_coin']}"
            # Non-native assets on the same wallet (USDT on the
            # BSC/ETH/TRON hot wallets) are otherwise invisible in
            # the list: the button shows the native coin only, so
            # e.g. swept USDT reads as a bare "0 BNB" on BSC.
            for coin, value in (balance.get("extra") or {}).items():
                if value:
                    amount += f" · {_fmt_num(value)} {coin}"
        sign = "⚠️ " if low else ""
        rows.append([_btn(f"{sign}{network} ({coins}): {amount}", f"ap_hot:{network}")])
    rows.append([_btn(_btns(lang_code)["admin_btn_sweep_now"], "ap_sweep_now")])
    rows.append(_back_row(lang_code))
    return messages["admin_hot_title"], _markup(rows)


async def _hot_wallet_view(lang_code: str, network: str, wallet):
    """One hot wallet: funding/main addresses, balance, alert threshold."""
    messages = _msgs(lang_code)
    buttons = _btns(lang_code)
    coins = hot_balances.HOT_NETWORK_COINS[network]
    async with aiohttp.ClientSession() as session:
        balances = await hot_balances.get_all_hot_balances(session, wallet)
    balance = balances.get(network)
    accounting = hot_balances.hot_accounting(
        balances,
        await DExecute.sum_balances_by_crypto(),
        await DExecute.sum_pending_withdrawals_by_coin(),
    )
    threshold = await DExecute.get_hot_min_balance(network)
    lines = [
        f"👛 {network} ({', '.join(coins)})",
        "",
        messages["admin_hot_funding"],
        f"<code>{wallet.hot_address(coins[0], network)}</code>",
        messages["admin_hot_main"],
        f"<code>{wallet.main_address(coins[0], network)}</code>",
        "",
    ]
    low = False
    if balance is None:
        lines.append(messages["admin_hot_balance_unknown"])
    else:
        lines.append(
            messages["admin_hot_balance"].format(
                amount=_fmt_num(balance["native"]), coin=balance["native_coin"]
            )
        )
        for coin, amount in balance["extra"].items():
            lines.append(
                messages["admin_hot_balance"].format(amount=_fmt_num(amount), coin=coin)
            )
        low = threshold is not None and balance["native"] < threshold
    lines.append(messages["admin_hot_accounting_title"])
    for coin in coins:
        acc = accounting.get((coin, network)) or {}
        lines.append(
            messages["admin_hot_owed"].format(
                coin=coin, amount=_fmt_num(acc.get("owed") or 0)
            )
        )
        available = acc.get("available")
        if available is None:
            lines.append(messages["admin_hot_available_unknown"].format(coin=coin))
        else:
            lines.append(
                messages["admin_hot_available"].format(
                    coin=coin, amount=_fmt_num(available)
                )
            )
    if threshold is not None:
        lines.append(
            messages["admin_hot_min_line"].format(
                amount=_fmt_num(threshold), coin=hot_balances.HOT_NATIVE_COIN[network]
            )
        )
    else:
        lines.append(messages["admin_hot_min_unset"])
    if low:
        lines.append(messages["admin_hot_low"])
    rows = [
        [_btn(buttons["admin_btn_refresh"], f"ap_hot:{network}")],
        [_btn(buttons["admin_btn_hot_min"], f"ap_hotmin:{network}")],
        [_btn(buttons["admin_btn_payout"], f"ap_payout:{network}")],
    ]
    if threshold is not None:
        rows.append(
            [_btn(buttons["admin_btn_hot_min_reset"], f"ap_hotmin_reset:{network}")]
        )
    rows.append([_btn(buttons["back"], "ap_wallets")])
    return "\n".join(lines), _markup(rows)


def _fmt_num(value) -> str:
    dec = Decimal(str(value))
    if dec == 0:
        return "0"
    return format(dec.normalize(), "f")


def _withdrawal_economics_lines(rows, rates) -> str:
    """Per-route withdrawal economics from measured network fees.

    For every (coin, network) with recorded chain fees: average
    payout, average actual network cost, flat fee charged so far,
    and the break-even flat fee (average network cost expressed in
    the coin) with its percentage of the average payout -- the
    number to compare WITHDRAW_FEES against when repricing.
    """
    from src.settings.config import WITHDRAW_DECIMALS

    grouped: dict = {}
    for row in rows:
        key = (row.coin, row.network, row.fee_coin)
        agg = grouped.setdefault(
            key,
            {
                "measured": 0,
                "network_sum": Decimal("0"),
                "ok_count": 0,
                "amount_sum": Decimal("0"),
                "charged_sum": Decimal("0"),
            },
        )
        agg["measured"] += int(row.count)
        agg["network_sum"] += Decimal(str(row.network_sum))
        if row.status in ("broadcast", "completed"):
            agg["ok_count"] += int(row.count)
            agg["amount_sum"] += Decimal(str(row.amount_sum))
            agg["charged_sum"] += Decimal(str(row.charged_sum))

    lines = []
    for (coin, network, fee_coin), agg in sorted(grouped.items()):
        measured = agg["measured"]
        if not measured:
            continue
        avg_amount = (
            agg["amount_sum"] / agg["ok_count"] if agg["ok_count"] else Decimal("0")
        )
        avg_network = agg["network_sum"] / measured
        price_coin = coin_price_in_fiat(coin, "USD", rates)
        price_fee = coin_price_in_fiat(fee_coin, "USD", rates) if fee_coin else None
        line = (
            f"<b>{coin}/{network}</b> n={measured} · "
            f"avg {_fmt_num(avg_amount)} {coin}\n"
            f"network ≈{_fmt_num(avg_network)} {fee_coin or '?'}"
        )
        if price_fee is not None:
            line += f" (≈${fmt_money_2dp(avg_network * price_fee)})"
        if price_coin and price_fee:
            network_usd_avg = avg_network * price_fee
            breakeven = network_usd_avg / price_coin
            quantum = Decimal(1).scaleb(-WITHDRAW_DECIMALS.get((coin, network), 8))
            breakeven = breakeven.quantize(quantum, rounding=ROUND_HALF_UP)
            line += f"\nbreakeven ≈{_fmt_num(breakeven)} {coin}"
            if avg_amount > 0:
                pct = (breakeven / avg_amount * 100).quantize(
                    Decimal("0.1"), rounding=ROUND_HALF_UP
                )
                line += f" ({_fmt_num(pct)}%)"
            charged_usd = agg["charged_sum"] * price_coin
            network_usd_total = agg["network_sum"] * price_fee
            if network_usd_total > 0:
                coverage = (charged_usd / network_usd_total * 100).quantize(
                    Decimal("0.1"), rounding=ROUND_HALF_UP
                )
                line += f" · coverage {_fmt_num(coverage)}%"
        lines.append(line)
    return "\n".join(lines)


async def _withdrawals_view(lang_code: str):
    messages = _msgs(lang_code)
    rows = await DExecute.select_withdrawal_fee_stats()
    if not rows:
        text = messages["admin_withdrawals_empty"]
    else:
        rates = {
            symbol: price
            for symbol, price in (await DExecute.select_all_crypto_rates() or [])
        }
        text = messages["admin_withdrawals_title"].format(
            lines=_withdrawal_economics_lines(rows, rates)
        )
    return text, _markup([_back_row(lang_code)])


async def _disputes_panel_view(lang_code: str):
    text, markup = await _disputes_view(lang_code)
    rows = list(markup.inline_keyboard) if markup is not None else []
    rows.append(_back_row(lang_code))
    return text, _markup(rows)


# ---------------------------------------------------------------- entry


@router.message(Command("admin"))
async def call_admin_panel(message: types.Message):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    text, markup = await _home_view(lang_code)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "ap_cancel")
async def panel_cancel(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    await state.clear()
    text, markup = await _home_view(lang_code)
    await _render(call, text, markup)


@router.callback_query(F.data == "ap_home")
async def panel_home(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    await state.clear()
    text, markup = await _home_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_stats")
async def panel_stats(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _stats_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_disputes")
async def panel_disputes(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _disputes_panel_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_wallets")
async def panel_wallets(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _wallets_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_sweep_now")
async def panel_sweep_now(call: types.CallbackQuery):
    """Run one sweep cycle immediately (all networks), then re-render."""
    lang_code = await _guard(call)
    if lang_code is None:
        return
    await call.answer()
    async with aiohttp.ClientSession() as session:
        stats = await sweep_worker._cycle(session)
    text, markup = await _wallets_view(lang_code)
    summary = _msgs(lang_code)["admin_sweep_now_done"].format(**stats)
    await _render(call, text + "\n\n" + summary, markup)


@router.callback_query(F.data.startswith("ap_hot:"))
async def panel_hot_wallet(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    network = call.data.split(":", 1)[1]
    if network not in hot_balances.HOT_NETWORKS:
        await call.answer()
        return
    wallet = wallet_hd.get_wallet()
    if wallet is None:
        text, markup = await _wallets_view(lang_code)
    else:
        text, markup = await _hot_wallet_view(lang_code, network, wallet)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("ap_hotmin_reset:"))
async def panel_hot_min_reset(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    network = call.data.split(":", 1)[1]
    if network not in hot_balances.HOT_NETWORKS:
        await call.answer()
        return
    await DExecute.set_hot_min_balance(network, None)
    wallet = wallet_hd.get_wallet()
    if wallet is None:
        text, markup = await _wallets_view(lang_code)
    else:
        text, markup = await _hot_wallet_view(lang_code, network, wallet)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("ap_hotmin:"))
async def panel_hot_min_prompt(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    network = call.data.split(":", 1)[1]
    if network not in hot_balances.HOT_NETWORKS:
        await call.answer()
        return
    await state.update_data(hot_network=network)
    await state.set_state(AdminPanel.hot_min_value.state)
    prompt = _msgs(lang_code)["admin_hot_min_prompt"].format(
        network=network, coin=hot_balances.HOT_NATIVE_COIN[network]
    )
    await _render(call, prompt, _cancel_markup(lang_code))
    await call.answer()


@router.message(StateFilter(AdminPanel.hot_min_value.state))
async def panel_hot_min_value(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    data = await state.get_data()
    network = data.get("hot_network", "")
    value = _parse_non_negative(message)
    if value is None or network not in hot_balances.HOT_NETWORKS:
        return await message.answer(
            _msgs(lang_code)["admin_fee_invalid"],
            reply_markup=_cancel_markup(lang_code),
        )
    await state.clear()
    await DExecute.set_hot_min_balance(network, value or None)
    logger.info(
        "Admin %s set hot min balance for %s: %s",
        message.from_user.id,
        network,
        value,
    )
    wallet = wallet_hd.get_wallet()
    if wallet is None:
        text, markup = await _wallets_view(lang_code)
    else:
        text, markup = await _hot_wallet_view(lang_code, network, wallet)
    await message.answer(text, reply_markup=markup)


# ---------------------------------------------------------- hot payouts


async def _hot_accounting(wallet):
    """Live operator-available amounts per (coin, network).

    Recomputed from current chain balances and DB obligations
    on every call, so top-ups, deposits, withdrawals and
    sweeps are reflected immediately.
    """
    async with aiohttp.ClientSession() as session:
        balances = await hot_balances.get_all_hot_balances(session, wallet)
    return hot_balances.hot_accounting(
        balances,
        await DExecute.sum_balances_by_crypto(),
        await DExecute.sum_pending_withdrawals_by_coin(),
    )


def _payout_route(data):
    """(coin, network) from FSM data, validated against hot wallets."""
    coin = data.get("payout_coin") or ""
    network = data.get("payout_network") or ""
    if coin in hot_balances.HOT_NETWORK_COINS.get(network, ()):
        return coin, network
    return None


def _parse_payout_amount(message, coin, network):
    """Positive amount exact at the route's smallest unit, or None."""
    amount = _parse_positive(message)
    if amount is None or not amount.is_finite():
        return None
    decimals = WITHDRAW_DECIMALS.get((coin, network))
    if decimals is not None:
        scaled = amount.scaleb(decimals)
        if scaled != scaled.to_integral_value():
            return None
    return amount


async def _ask_payout_address(call, state, lang_code, coin, network):
    await state.update_data(
        payout_coin=coin,
        payout_network=network,
        payout_address=None,
        payout_amount=None,
    )
    await state.set_state(AdminPanel.payout_address.state)
    prompt = _msgs(lang_code)["admin_payout_address_prompt"].format(
        coin=coin, network=network
    )
    await _render(call, prompt, _cancel_markup(lang_code))


def _payout_confirm_markup(lang_code):
    buttons = _btns(lang_code)
    return _markup(
        [
            [_btn(buttons["admin_btn_payout_send"], "ap_payout_send")],
            [_btn(buttons["admin_btn_cancel"], "ap_cancel")],
        ]
    )


@router.callback_query(F.data.startswith("ap_payout:"))
async def panel_payout_start(call: types.CallbackQuery, state: FSMContext):
    """Start a hot-wallet payout: pick the coin, then the address."""
    lang_code = await _guard(call)
    if lang_code is None:
        return
    network = call.data.split(":", 1)[1]
    if network not in hot_balances.HOT_NETWORKS:
        await call.answer()
        return
    coins = hot_balances.HOT_NETWORK_COINS[network]
    if len(coins) == 1:
        await _ask_payout_address(call, state, lang_code, coins[0], network)
        await call.answer()
        return
    await state.update_data(
        payout_network=network,
        payout_coin=None,
        payout_address=None,
        payout_amount=None,
    )
    rows = [[_btn(coin, f"ap_payout_coin:{network}:{coin}")] for coin in coins]
    rows.append([_btn(_btns(lang_code)["back"], f"ap_hot:{network}")])
    text = _msgs(lang_code)["admin_payout_choose_coin"].format(network=network)
    await _render(call, text, _markup(rows))
    await call.answer()


@router.callback_query(F.data.startswith("ap_payout_coin:"))
async def panel_payout_coin(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    parts = (call.data or "").split(":")
    if len(parts) != 3:
        await call.answer()
        return
    _, network, coin = parts
    if coin not in hot_balances.HOT_NETWORK_COINS.get(network, ()):
        await call.answer()
        return
    await _ask_payout_address(call, state, lang_code, coin, network)
    await call.answer()


@router.message(StateFilter(AdminPanel.payout_address.state))
async def panel_payout_address(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    route = _payout_route(await state.get_data())
    if route is None:
        await state.clear()
        text, markup = await _wallets_view(lang_code)
        return await message.answer(text, reply_markup=markup)
    coin, network = route
    address = (message.text or "").strip()
    if not chain_signing.validate_address(network, address):
        return await message.answer(
            _msgs(lang_code)["admin_payout_address_invalid"].format(
                coin=coin, network=network
            ),
            reply_markup=_cancel_markup(lang_code),
        )
    await state.update_data(payout_address=address)
    await state.set_state(AdminPanel.payout_amount.state)
    return await message.answer(
        _msgs(lang_code)["admin_payout_amount_prompt"].format(
            coin=coin, address=html.escape(address)
        ),
        reply_markup=_cancel_markup(lang_code),
    )


@router.message(StateFilter(AdminPanel.payout_amount.state))
async def panel_payout_amount(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    data = await state.get_data()
    route = _payout_route(data)
    if route is None:
        await state.clear()
        text, markup = await _wallets_view(lang_code)
        return await message.answer(text, reply_markup=markup)
    coin, network = route
    amount = _parse_payout_amount(message, coin, network)
    if amount is None:
        return await message.answer(
            _msgs(lang_code)["admin_payout_amount_invalid"].format(
                coin=coin, decimals=WITHDRAW_DECIMALS.get((coin, network), 0)
            ),
            reply_markup=_cancel_markup(lang_code),
        )
    messages = _msgs(lang_code)
    wallet = wallet_hd.get_wallet()
    available = None
    if wallet is not None:
        acc = (await _hot_accounting(wallet)).get((coin, network)) or {}
        available = acc.get("available")
    if available is None:
        return await message.answer(
            messages["admin_hot_available_unknown"].format(coin=coin),
            reply_markup=_cancel_markup(lang_code),
        )
    if amount > available:
        return await message.answer(
            messages["admin_payout_amount_exceeds"].format(
                coin=coin, available=_fmt_num(available)
            ),
            reply_markup=_cancel_markup(lang_code),
        )
    await state.update_data(payout_amount=_fmt_num(amount))
    await state.set_state(AdminPanel.payout_confirm.state)
    text = messages["admin_payout_confirm"].format(
        coin=coin,
        network=network,
        amount=_fmt_num(amount),
        address=html.escape(data.get("payout_address") or ""),
    )
    text += "\n\n" + messages["admin_hot_available"].format(
        coin=coin, amount=_fmt_num(available)
    )
    return await message.answer(
        text,
        reply_markup=_payout_confirm_markup(lang_code),
    )


@router.callback_query(F.data == "ap_payout_send")
async def panel_payout_send(call: types.CallbackQuery, state: FSMContext):
    """Broadcast the confirmed payout from the hot wallet."""
    lang_code = await _guard(call)
    if lang_code is None:
        return
    data = await state.get_data()
    route = _payout_route(data)
    address = (data.get("payout_address") or "").strip()
    try:
        amount = Decimal(str(data.get("payout_amount") or ""))
    except InvalidOperation:
        amount = None
    wallet = wallet_hd.get_wallet()
    if (
        route is None
        or amount is None
        or not amount.is_finite()
        or amount <= 0
        or not chain_signing.validate_address(route[1], address)
        or wallet is None
    ):
        await state.clear()
        text, markup = await _wallets_view(lang_code)
        await _render(call, text, markup)
        await call.answer()
        return
    coin, network = route
    acc = (await _hot_accounting(wallet)).get((coin, network)) or {}
    available = acc.get("available")
    if available is None or amount > available:
        await state.clear()
        if available is None:
            text = _msgs(lang_code)["admin_hot_available_unknown"].format(coin=coin)
        else:
            text = _msgs(lang_code)["admin_payout_amount_exceeds"].format(
                coin=coin, available=_fmt_num(available)
            )
        back_markup = _markup([[_btn(_btns(lang_code)["back"], f"ap_hot:{network}")]])
        await _render(call, text, back_markup)
        await call.answer()
        return
    # Clear first: a stale confirm tap afterwards finds no payout
    # data and can never broadcast twice.
    await state.clear()
    await call.answer()
    payout = SimpleNamespace(coin=coin, network=network, amount=amount, address=address)
    back_markup = _markup([[_btn(_btns(lang_code)["back"], f"ap_hot:{network}")]])
    try:
        async with aiohttp.ClientSession() as session:
            txid = await withdrawal_worker._broadcast(session, wallet, payout)
    except Exception as exc:  # noqa: BLE001 - show any failure to the admin
        logger.warning(
            "Admin %s hot payout %s/%s failed: %s",
            call.from_user.id,
            coin,
            network,
            exc,
        )
        text = _msgs(lang_code)["admin_payout_failed"].format(
            error=html.escape(str(exc)[:300])
        )
        await _render(call, text, back_markup)
        return
    logger.info(
        "Admin %s hot payout sent %s %s (%s) to %s: %s",
        call.from_user.id,
        _fmt_num(amount),
        coin,
        network,
        address,
        txid,
    )
    text = _msgs(lang_code)["admin_payout_sent"].format(
        coin=coin,
        network=network,
        amount=_fmt_num(amount),
        txid=html.escape(str(txid or "—")),
    )
    await _render(call, text, back_markup)


@router.callback_query(F.data == "ap_withdrawals")
async def panel_withdrawals(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _withdrawals_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


# ---------------------------------------------------------------- settings


async def _settings_view(lang_code: str):
    enabled = (await DExecute.get_bot_setting("captcha_enabled")) == "1"
    sweeps_on = await DExecute.get_sweeps_enabled()
    interval = await DExecute.get_sweep_interval_seconds()
    messages = _msgs(lang_code)
    buttons = _btns(lang_code)
    state_key = "admin_captcha_state_on" if enabled else "admin_captcha_state_off"
    sweeps_state_key = (
        "admin_captcha_state_on" if sweeps_on else "admin_captcha_state_off"
    )
    text = messages["admin_captcha_view"].format(state=messages[state_key])
    text += "\n" + messages["admin_sweeps_line"].format(
        state=messages[sweeps_state_key], seconds=interval
    )
    sign = "🟢" if enabled else "🔘"
    sweeps_sign = "🟢" if sweeps_on else "🔘"
    rows = [
        [_btn(f"{sign} {buttons['admin_btn_captcha']}", "ap_captcha_toggle")],
        [_btn(f"{sweeps_sign} {buttons['admin_btn_sweeps']}", "ap_sweeps_toggle")],
        [_btn(buttons["admin_btn_sweep_interval"], "ap_sweep_interval")],
        [_btn(buttons["admin_btn_fees"], "ap_fees")],
        _back_row(lang_code),
    ]
    return text, _markup(rows)


@router.callback_query(F.data == "ap_settings")
async def panel_settings(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _settings_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_captcha_toggle")
async def panel_captcha_toggle(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    enabled = (await DExecute.get_bot_setting("captcha_enabled")) == "1"
    await DExecute.set_bot_setting("captcha_enabled", "0" if enabled else "1")
    text, markup = await _settings_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_sweeps_toggle")
async def panel_sweeps_toggle(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    current = await DExecute.get_sweeps_enabled()
    await DExecute.set_sweeps_enabled(not current)
    logger.info("Admin %s sweeps %s", call.from_user.id, "on" if not current else "off")
    text, markup = await _settings_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_sweep_interval")
async def panel_sweep_interval_prompt(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    await state.set_state(AdminPanel.sweep_interval_value.state)
    prompt = _msgs(lang_code)["admin_sweep_interval_prompt"].format(
        seconds=await DExecute.get_sweep_interval_seconds()
    )
    await _render(call, prompt, _cancel_markup(lang_code))
    await call.answer()


@router.message(StateFilter(AdminPanel.sweep_interval_value.state))
async def panel_sweep_interval_value(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    try:
        seconds = int((message.text or "").strip())
    except ValueError:
        seconds = None
    if seconds is None or not 30 <= seconds <= 86400:
        return await message.answer(
            _msgs(lang_code)["admin_sweep_interval_invalid"],
            reply_markup=_cancel_markup(lang_code),
        )
    await state.clear()
    await DExecute.set_sweep_interval_seconds(seconds)
    logger.info("Admin %s set sweep interval %ss", message.from_user.id, seconds)
    text, markup = await _settings_view(lang_code)
    await message.answer(text, reply_markup=markup)


async def _fees_view(lang_code: str):
    """Withdrawal fee per route; ✏️ marks an admin-panel override."""
    messages = _msgs(lang_code)
    buttons = _btns(lang_code)
    rows = []
    for coin, network in WITHDRAW_FEES:
        fee = await DExecute.get_withdraw_fee(coin, network)
        override = await DExecute.get_withdraw_fee_override(coin, network)
        marker = " ✏️" if override is not None else ""
        amount = _fmt_num(fee if fee is not None else Decimal(0))
        rows.append(
            [
                _btn(
                    f"{coin}/{network}: {amount} {coin}{marker}",
                    f"ap_fee:{coin}:{network}",
                )
            ]
        )
    rows.append([_btn(buttons["back"], "ap_settings")])
    return messages["admin_fees_title"], _markup(rows)


async def _fee_view(lang_code: str, coin: str, network: str):
    messages = _msgs(lang_code)
    buttons = _btns(lang_code)
    fee = await DExecute.get_withdraw_fee(coin, network)
    override = await DExecute.get_withdraw_fee_override(coin, network)
    default = WITHDRAW_FEES.get((coin, network), Decimal(0))
    source_key = (
        "admin_fee_source_admin" if override is not None else "admin_fee_source_config"
    )
    text = messages["admin_fee_view"].format(
        coin=coin,
        network=network,
        fee=_fmt_num(fee if fee is not None else Decimal(0)),
        source=messages[source_key],
        default=_fmt_num(default),
    )
    rows = [[_btn(buttons["admin_btn_fee_set"], f"ap_fee_set:{coin}:{network}")]]
    if override is not None:
        rows.append(
            [_btn(buttons["admin_btn_fee_reset"], f"ap_fee_reset:{coin}:{network}")]
        )
    rows.append([_btn(buttons["back"], "ap_fees")])
    return text, _markup(rows)


@router.callback_query(F.data == "ap_fees")
async def panel_fees(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _fees_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("ap_fee"))
async def panel_fee_action(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    data = call.data or ""
    parts = data.split(":")
    if len(parts) != 3 or (parts[1], parts[2]) not in WITHDRAW_FEES:
        await call.answer()
        return
    coin, network = parts[1], parts[2]
    if data.startswith("ap_fee_set:"):
        await state.update_data(fee_coin=coin, fee_network=network)
        await state.set_state(AdminPanel.fee_value.state)
        prompt = _msgs(lang_code)["admin_fee_set_prompt"].format(
            coin=coin,
            network=network,
            default=_fmt_num(WITHDRAW_FEES[(coin, network)]),
        )
        await _render(call, prompt, _cancel_markup(lang_code))
    elif data.startswith("ap_fee_reset:"):
        await DExecute.clear_withdraw_fee_override(coin, network)
        text, markup = await _fee_view(lang_code, coin, network)
        await _render(call, text, markup)
    else:  # ap_fee:{coin}:{network} — detail page
        text, markup = await _fee_view(lang_code, coin, network)
        await _render(call, text, markup)
    await call.answer()


@router.message(StateFilter(AdminPanel.fee_value.state))
async def panel_fee_value(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    data = await state.get_data()
    coin, network = data.get("fee_coin", ""), data.get("fee_network", "")
    value = _parse_non_negative(message)
    if value is None or (coin, network) not in WITHDRAW_FEES:
        return await message.answer(
            _msgs(lang_code)["admin_fee_invalid"],
            reply_markup=_cancel_markup(lang_code),
        )
    await state.clear()
    await DExecute.set_withdraw_fee_override(coin, network, value)
    logger.info(
        "Admin %s set withdraw fee %s/%s = %s",
        message.from_user.id,
        coin,
        network,
        value,
    )
    text, markup = await _fee_view(lang_code, coin, network)
    await message.answer(text, reply_markup=markup)


# ---------------------------------------------------------------- coins


@router.callback_query(F.data == "ap_coins")
async def panel_coins(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _coins_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("ap_coin_toggle_"))
async def panel_coin_toggle(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    name = call.data.split("_", 3)[3]
    rows = {row.name: row.status for row in await DExecute.select_all_listing_crypto()}
    if name not in rows:
        return await call.answer(
            _msgs(lang_code)["admin_coin_not_listed"].format(coin=name),
            show_alert=True,
        )
    await DExecute.update_listing_status(name, not rows[name])
    text, markup = await _coins_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data == "ap_coin_add")
async def panel_coin_add(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    await state.set_state(AdminPanel.add_coin.state)
    await _render(
        call, _msgs(lang_code)["admin_add_coin_prompt"], _cancel_markup(lang_code)
    )
    await call.answer()


@router.message(StateFilter(AdminPanel.add_coin.state))
async def panel_add_coin_message(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    messages = _msgs(lang_code)
    symbol = _parse_symbol(message.text)
    if symbol is None:
        return await message.answer(messages["admin_addcoin_usage"])
    await state.clear()
    existing = {
        row.name: row.status for row in await DExecute.select_all_listing_crypto()
    }
    if symbol in existing and existing[symbol]:
        answer = messages["admin_coin_already_listed"].format(coin=symbol)
    elif symbol in existing:
        if await DExecute.update_listing_status(symbol, True):
            answer = messages["admin_coin_reenabled"].format(coin=symbol)
        else:
            answer = messages["admin_coin_enable_failed"].format(coin=symbol)
    elif await DExecute.add_listing_crypto(symbol):
        answer = messages["admin_coin_added"].format(coin=symbol)
    else:
        answer = messages["admin_coin_not_on_binance"].format(coin=symbol)
    logger.info("Admin %s listed coin %s via panel", message.from_user.id, symbol)
    await message.answer(answer)
    text, markup = await _coins_view(lang_code)
    await message.answer(text, reply_markup=markup)


# ---------------------------------------------------------------- payments


@router.callback_query(F.data == "ap_pays")
async def panel_payments(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _payments_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("ap_pay_del_"))
async def panel_payment_delete(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    messages = _msgs(lang_code)
    try:
        payment_id = int(call.data.split("_")[-1])
    except ValueError:
        return await call.answer(messages["admin_pay_not_found"], show_alert=True)
    display = None
    for payment in await DExecute.select_payments():
        if payment[0].id == payment_id:
            display = _local_part(payment[0].name, lang_code)
            break
    if display is None or not await DExecute.delete_payments_admin(payment_id):
        return await call.answer(messages["admin_pay_not_found"], show_alert=True)
    await call.answer(messages["admin_pay_deleted"].format(name=display))
    text, markup = await _payments_view(lang_code)
    await _render(call, text, markup)


@router.callback_query(F.data == "ap_pay_add")
async def panel_payment_add(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    await state.clear()
    buttons = _btns(lang_code)
    rows = [
        [_btn("RUB", "ap_pay_cur_RUB"), _btn("USD", "ap_pay_cur_USD")],
        [_btn(buttons["admin_btn_cancel"], "ap_cancel")],
    ]
    await _render(call, _msgs(lang_code)["admin_pay_currency_prompt"], _markup(rows))
    await call.answer()


@router.callback_query(F.data.startswith("ap_pay_cur_"))
async def panel_payment_currency(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    currency = call.data.rsplit("_", 1)[-1]
    if currency not in ("RUB", "USD"):
        return await call.answer(
            _msgs(lang_code)["admin_pay_not_found"], show_alert=True
        )
    async with fsm_data(state) as data:
        data["pay_currency"] = currency
    await state.set_state(AdminPanel.pay_name_en.state)
    await _render(
        call,
        _msgs(lang_code)["admin_pay_name_en_prompt"],
        _cancel_markup(lang_code),
    )
    await call.answer()


async def _pay_step_value(message: types.Message, prompt_key: str, lang_code: str):
    """Validate one catalogue part: non-empty, no '_' (the separator)."""
    value = (message.text or "").strip()
    if not value or "_" in value or len(value) > 40:
        await message.answer(
            _msgs(lang_code)[prompt_key], reply_markup=_cancel_markup(lang_code)
        )
        return None
    return value


@router.message(StateFilter(AdminPanel.pay_name_en.state))
async def panel_pay_name_en(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    value = await _pay_step_value(message, "admin_pay_name_en_prompt", lang_code)
    if value is None:
        return
    async with fsm_data(state) as data:
        data["pay_name_en"] = value
    await state.set_state(AdminPanel.pay_name_ru.state)
    await message.answer(
        _msgs(lang_code)["admin_pay_name_ru_prompt"],
        reply_markup=_cancel_markup(lang_code),
    )


@router.message(StateFilter(AdminPanel.pay_name_ru.state))
async def panel_pay_name_ru(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    value = await _pay_step_value(message, "admin_pay_name_ru_prompt", lang_code)
    if value is None:
        return
    async with fsm_data(state) as data:
        data["pay_name_ru"] = value
    await state.set_state(AdminPanel.pay_type_en.state)
    await message.answer(
        _msgs(lang_code)["admin_pay_type_en_prompt"],
        reply_markup=_cancel_markup(lang_code),
    )


@router.message(StateFilter(AdminPanel.pay_type_en.state))
async def panel_pay_type_en(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    value = await _pay_step_value(message, "admin_pay_type_en_prompt", lang_code)
    if value is None:
        return
    async with fsm_data(state) as data:
        data["pay_type_en"] = value
    await state.set_state(AdminPanel.pay_type_ru.state)
    await message.answer(
        _msgs(lang_code)["admin_pay_type_ru_prompt"],
        reply_markup=_cancel_markup(lang_code),
    )


@router.message(StateFilter(AdminPanel.pay_type_ru.state))
async def panel_pay_type_ru(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    value = await _pay_step_value(message, "admin_pay_type_ru_prompt", lang_code)
    if value is None:
        return
    data = await state.get_data()
    currency = data.get("pay_currency", "RUB")
    name = f"{data.get('pay_name_en', '')}_{data.get('pay_name_ru', '')}"
    type_ = f"{data.get('pay_type_en', '')}_{value}"
    await state.clear()
    await DExecute.add_payments_admin(name, type_, currency)
    logger.info(
        "Admin %s added payment catalogue row %s (%s)",
        message.from_user.id,
        name,
        currency,
    )
    display = _local_part(name, lang_code)
    await message.answer(
        _msgs(lang_code)["admin_pay_added"].format(name=display, currency=currency)
    )
    text, markup = await _payments_view(lang_code)
    await message.answer(text, reply_markup=markup)


# ---------------------------------------------------------------- limits


@router.callback_query(F.data == "ap_limits")
async def panel_limits(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    text, markup = await _limits_view(lang_code)
    await _render(call, text, markup)
    await call.answer()


@router.callback_query(F.data.startswith("ap_limit_del_"))
async def panel_limit_delete(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    name = call.data.split("_", 3)[3]
    if await DExecute.delete_limitations_crypto(name):
        await call.answer(_msgs(lang_code)["admin_limit_deleted"].format(coin=name))
    else:
        await call.answer(_msgs(lang_code)["admin_pay_not_found"], show_alert=True)
    text, markup = await _limits_view(lang_code)
    await _render(call, text, markup)


@router.callback_query(F.data == "ap_limit_add")
async def panel_limit_add(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    messages = _msgs(lang_code)
    coins = await DExecute.select_listing_crypto()
    if not coins:
        return await call.answer(messages["admin_coins_empty"], show_alert=True)
    await state.clear()
    rows = [[_btn(coin, f"ap_limit_coin_{coin}")] for coin in coins]
    rows.append([_btn(_btns(lang_code)["admin_btn_cancel"], "ap_cancel")])
    await _render(call, messages["admin_limit_coin_prompt"], _markup(rows))
    await call.answer()


@router.callback_query(F.data.startswith("ap_limit_coin_"))
async def panel_limit_coin(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    coin = call.data.split("_", 3)[3]
    async with fsm_data(state) as data:
        data["limit_coin"] = coin
    await state.set_state(AdminPanel.limit_buy.state)
    await _render(
        call,
        _msgs(lang_code)["admin_limit_buy_prompt"].format(coin=coin),
        _cancel_markup(lang_code),
    )
    await call.answer()


def _parse_positive(message: types.Message) -> Decimal | None:
    try:
        value = Decimal((message.text or "").strip().replace(",", "."))
    except InvalidOperation:
        return None
    return value if value > 0 else None


def _parse_non_negative(message: types.Message) -> Decimal | None:
    """Like _parse_positive but 0 is allowed (free fee / alert off)."""
    try:
        value = Decimal((message.text or "").replace(" ", "").strip().replace(",", "."))
    except InvalidOperation:
        return None
    return value if value >= 0 else None


@router.message(StateFilter(AdminPanel.limit_buy.state))
async def panel_limit_buy(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    value = _parse_positive(message)
    if value is None:
        return await message.answer(
            _msgs(lang_code)["admin_limit_invalid"],
            reply_markup=_cancel_markup(lang_code),
        )
    data = await state.get_data()
    async with fsm_data(state) as fsm:
        fsm["limit_buy"] = str(value)
    await state.set_state(AdminPanel.limit_sell.state)
    await message.answer(
        _msgs(lang_code)["admin_limit_sell_prompt"].format(
            coin=data.get("limit_coin", "")
        ),
        reply_markup=_cancel_markup(lang_code),
    )


@router.message(StateFilter(AdminPanel.limit_sell.state))
async def panel_limit_sell(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    value = _parse_positive(message)
    if value is None:
        return await message.answer(
            _msgs(lang_code)["admin_limit_invalid"],
            reply_markup=_cancel_markup(lang_code),
        )
    data = await state.get_data()
    coin = data.get("limit_coin", "")
    buy = data.get("limit_buy", "")
    await state.clear()
    await DExecute.set_limitations_crypto(coin, buy, value)
    logger.info(
        "Admin %s set limits for %s: buy=%s sell=%s",
        message.from_user.id,
        coin,
        buy,
        value,
    )
    await message.answer(
        _msgs(lang_code)["admin_limit_set"].format(coin=coin, buy=buy, sell=value)
    )
    text, markup = await _limits_view(lang_code)
    await message.answer(text, reply_markup=markup)


# ---------------------------------------------------------------- broadcast


def _broadcast_category(data) -> str:
    category = (data or {}).get("broadcast_type")
    return (
        category
        if category in (NOTIFICATION_NEWS, NOTIFICATION_MARKETING)
        else NOTIFICATION_NEWS
    )


def _broadcast_type_label(lang_code: str, category: str) -> str:
    buttons = _btns(lang_code)
    if category == NOTIFICATION_MARKETING:
        return buttons["notification_marketing_btn"]
    return buttons["notification_news_btn"]


@router.callback_query(F.data == "ap_broadcast")
async def panel_broadcast(call: types.CallbackQuery):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    buttons = _btns(lang_code)
    rows = [
        [_btn(buttons["notification_news_btn"], "ap_broadcast_type_news")],
        [
            _btn(
                buttons["notification_marketing_btn"],
                "ap_broadcast_type_marketing",
            )
        ],
        [_btn(buttons["admin_btn_cancel"], "ap_cancel")],
    ]
    await _render(
        call,
        _msgs(lang_code)["admin_broadcast_type_title"],
        _markup(rows),
    )
    await call.answer()


@router.callback_query(F.data.startswith("ap_broadcast_type_"))
async def panel_broadcast_type(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    category = call.data[len("ap_broadcast_type_") :]
    if category not in (NOTIFICATION_NEWS, NOTIFICATION_MARKETING):
        await call.answer()
        return
    async with fsm_data(state) as data:
        data["broadcast_type"] = category
        data.pop("broadcast_text", None)
    await state.set_state(AdminPanel.broadcast_text.state)
    await _render(
        call,
        _msgs(lang_code)["admin_broadcast_prompt"],
        _cancel_markup(lang_code),
    )
    await call.answer()


@router.message(StateFilter(AdminPanel.broadcast_text.state))
async def panel_broadcast_text(message: types.Message, state: FSMContext):
    lang_code = await _guard_message(message)
    if lang_code is None:
        return
    text = (message.text or "").strip()
    if not text:
        return await message.answer(
            _msgs(lang_code)["admin_broadcast_prompt"],
            reply_markup=_cancel_markup(lang_code),
        )
    async with fsm_data(state) as data:
        data["broadcast_text"] = text
    await state.set_state(AdminPanel.broadcast_confirm.state)
    saved = await state.get_data()
    category = _broadcast_category(saved)
    count = len(await DExecute.notification_recipients(category))
    buttons = _btns(lang_code)
    rows = [
        [
            _btn(buttons["admin_btn_confirm"], "ap_broadcast_ok"),
            _btn(buttons["admin_btn_cancel"], "ap_cancel"),
        ]
    ]
    confirm_text = _msgs(lang_code)["admin_broadcast_confirm"].format(
        count=count, text=text
    )
    await message.answer(
        f"{_broadcast_type_label(lang_code, category)}\n\n{confirm_text}",
        reply_markup=_markup(rows),
    )


@router.callback_query(F.data == "ap_broadcast_ok")
async def panel_broadcast_ok(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _guard(call)
    if lang_code is None:
        return
    data = await state.get_data()
    text = data.get("broadcast_text", "")
    category = _broadcast_category(data)
    await state.clear()
    if not text:
        return await call.answer(_msgs(lang_code)["admin_cancelled"], show_alert=True)
    await call.answer()
    recipients = await DExecute.notification_recipients(category)
    sent = 0
    failed = 0
    for user_id, sound_enabled in recipients:
        try:
            await call.bot.send_message(
                user_id,
                text,
                disable_notification=not sound_enabled,
            )
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)
    logger.info(
        "Admin %s broadcast finished: type=%s sent=%s failed=%s",
        call.from_user.id,
        category,
        sent,
        failed,
    )
    home_text, home_markup = await _home_view(lang_code)
    done_text = _msgs(lang_code)["admin_broadcast_done"].format(
        sent=sent, failed=failed
    )
    await _render(call, f"{done_text}\n\n{home_text}", home_markup)
