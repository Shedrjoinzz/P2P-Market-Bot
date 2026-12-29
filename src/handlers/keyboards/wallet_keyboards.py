from decimal import Decimal

from aiogram.types import InlineKeyboardButton

from src.database.dbase import DExecute
from src.handlers.keyboards._markup import _MarkupBuilder, nav_row
from src.system import coin_registry
from src.system.message_system import _messages


def withdraw_network_label(coin: str, network: str) -> str:
    return coin_registry.withdraw_label(coin, network)


def _balance_label(balance) -> str:
    return format(Decimal(str(balance)).normalize(), "f")


async def withdraw_coins_keyboard(lang_code: str, user_id=None):
    """Every listed coin, like the deposit picker: locked (no instant
    withdrawal route, e.g. GRAM) coins get a 🔒, withdrawable ones
    show the user's positive balance. Withdrawable coins missing
    from the listing still appear so listing drift cannot hide an
    enabled route. Back returns to the wallet screen."""
    listing = [
        str(coin).upper() for coin in (await DExecute.select_listing_crypto() or [])
    ]
    coins = listing or list(coin_registry.WITHDRAW_COINS)
    for coin in coin_registry.WITHDRAW_COINS:
        if coin not in coins:
            coins.append(coin)
    balances = {}
    if user_id is not None:
        balances = {
            str(coin).upper(): balance
            for coin, balance in (await DExecute.select_all_balances(user_id) or [])
        }
    builder = _MarkupBuilder()
    for coin in coins:
        locked = not coin_registry.withdraw_networks(coin)
        text = f"🔒 {coin}" if locked else coin
        balance = balances.get(coin)
        if not locked and balance and Decimal(str(balance)) > 0:
            text = f"{coin} · {_balance_label(balance)}"
        builder.add(
            InlineKeyboardButton(text=text, callback_data=f"withdraw_coin_{coin}")
        )
    builder.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="wallet"
        )
    )
    return builder.build()


def withdraw_networks_keyboard(coin: str, lang_code: str):
    builder = _MarkupBuilder()
    for network in coin_registry.withdraw_networks(coin):
        builder.add(
            InlineKeyboardButton(
                text=withdraw_network_label(coin, network),
                callback_data=f"withdraw_net_{coin}_{network}",
            )
        )
    builder.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="withdraw_"
        )
    )
    return builder.build()


async def crypto_deposit(lang_code):
    inline_markup = _MarkupBuilder()
    for cryptocurrency in await DExecute.select_listing_crypto():
        # Only coins with a real deposit route belong in the picker;
        # listed coins without one (e.g. BNB/SOL/DOGE today) would
        # otherwise dead-end on the "contact support" message.
        if not coin_registry.deposit_networks(str(cryptocurrency).upper()):
            continue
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
    return coin_registry.deposit_label(coin, network)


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


async def selection_wallet(lang_code, show_zero_balances=False):
    inline_markup = _MarkupBuilder()
    in1 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["deposit"], callback_data="deposit"
    )
    in2 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["withdraw"], callback_data="withdraw_"
    )
    in3 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["checks"], callback_data="checks_menu"
    )
    # Balance-visibility toggle: the label names the mode the tap will
    # switch to; the choice is persisted on the user row (see wallet.py).
    if show_zero_balances:
        in_toggle = InlineKeyboardButton(
            text=_messages["button"][lang_code]["wallet_show_active_balances"],
            callback_data="wallet_active_only",
        )
    else:
        in_toggle = InlineKeyboardButton(
            text=_messages["button"][lang_code]["wallet_show_all_balances"],
            callback_data="wallet_show_all",
        )
    in4 = InlineKeyboardButton(
        text=_messages["button"][lang_code]["back"], callback_data="back_menu"
    )
    inline_markup.add(in1, in2)
    inline_markup.add(in3)
    inline_markup.add(in_toggle)
    inline_markup.add(in4)
    return inline_markup.build()


def _fmt_amount(amount) -> str:
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return format(dec.normalize(), "f")


def checks_menu_keyboard(lang_code):
    inline_markup = _MarkupBuilder()
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["check_create_btn"],
            callback_data="check_create",
        )
    )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["check_activate_btn"],
            callback_data="check_activate",
        )
    )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["my_checks_btn"],
            callback_data="checks_list_1",
        )
    )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="wallet"
        )
    )
    return inline_markup.build()


def check_coins_keyboard(lang_code, balances):
    """balances: [(coin, available)] with available > 0."""
    inline_markup = _MarkupBuilder()
    for coin, available in balances:
        inline_markup.add(
            InlineKeyboardButton(
                text=f"{coin} • {_fmt_amount(available)}",
                callback_data=f"check_coin_{coin}",
            )
        )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="checks_menu"
        )
    )
    return inline_markup.build()


def check_confirm_keyboard(lang_code):
    inline_markup = _MarkupBuilder()
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["check_confirm_btn"],
            callback_data="check_confirm_create",
        )
    )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="checks_menu"
        )
    )
    return inline_markup.build()


def check_password_keyboard(lang_code, code):
    inline_markup = _MarkupBuilder()
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["check_password_btn"],
            callback_data=f"check_password_{code}",
        )
    )
    return inline_markup.build()


def check_claim_keyboard(lang_code, code, amount, coin):
    inline_markup = _MarkupBuilder()
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["check_claim_btn"].format(
                amount=_fmt_amount(amount), coin=coin
            ),
            callback_data=f"check_claim_{code}",
        )
    )
    return inline_markup.build()


_CHECK_STATUS_EMOJI = {"active": "🟢", "claimed": "✅", "cancelled": "❌"}


def checks_list_keyboard(lang_code, page_items, page, total_pages):
    inline_markup = _MarkupBuilder()
    for check in page_items:
        emoji = _CHECK_STATUS_EMOJI.get(check.status, "🔘")
        lock = "🔒" if getattr(check, "password_hash", None) else ""
        inline_markup.add(
            InlineKeyboardButton(
                text=f"{emoji}{lock} #{check.id} • {_fmt_amount(check.amount)} {check.coin}",
                callback_data=f"check_view_{check.id}",
            )
        )
    row = nav_row(
        f"checksPage_{page - 1}" if page > 1 else None,
        f"checksPage_{page + 1}" if page < total_pages else None,
    )
    if row:
        inline_markup.rows.append(row)
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"], callback_data="checks_menu"
        )
    )
    return inline_markup.build()


def check_view_keyboard(lang_code, check, link_url=None):
    inline_markup = _MarkupBuilder()
    if check.status == "active":
        if link_url:
            inline_markup.add(
                InlineKeyboardButton(
                    text=_messages["button"][lang_code]["check_link_btn"],
                    url=link_url,
                )
            )
        inline_markup.add(
            InlineKeyboardButton(
                text=_messages["button"][lang_code]["check_cancel_btn"],
                callback_data=f"check_cancel_{check.id}",
            )
        )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data="checks_list_1",
        )
    )
    return inline_markup.build()


def check_cancel_confirm_keyboard(lang_code, check_id):
    inline_markup = _MarkupBuilder()
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["check_cancel_btn"],
            callback_data=f"check_cancelConfirm_{check_id}",
        )
    )
    inline_markup.add(
        InlineKeyboardButton(
            text=_messages["button"][lang_code]["back"],
            callback_data=f"check_view_{check_id}",
        )
    )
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
