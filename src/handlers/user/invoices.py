"""Invoices: USD payment requests payable from another user's balance.

Flow: Invoices -> create (type -> USD amount -> confirm) opens an
active invoice and posts its ``?start=IV<code>`` deep link. Anyone who
opens the link (or pastes the code via "Pay invoice") picks a coin
their balance can cover — the USD total is converted at the stored
Binance USDT rate — optionally adds a comment / anonymous flag when
the creator allows it, and confirms. Payment is one atomic internal
transfer; one-time invoices then close, multi-use invoices keep
collecting. The creator manages QR/share, permissions, an optional
hidden message (revealed to the payer after payment) and deletion
from the owner view.
"""

import logging
import re
import uuid
from decimal import ROUND_UP, Decimal, InvalidOperation
from html import escape
from io import BytesIO
from urllib.parse import quote

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile

from loader import bot, router
from src.database._common import _to_decimal
from src.database.dbase import DExecute
from src.database.invoices_repo import INVOICE_ACTIVE, INVOICE_ONCE
from src.database.model import normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.handlers.keyboards._markup import paginate
from src.states.state import InvoiceActivate, InvoiceCreate, InvoiceEdit, InvoicePay
from src.system import coin_registry
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

_bot_username: str | None = None

_MAX_INVOICE_AMOUNT_USD = Decimal("1000000")
_CENT = Decimal("0.01")
_COIN_QUANTUM = Decimal("0.00000001")
_COMMENT_MAX_LENGTH = 256
_PREFERRED_COIN_ORDER = ("BTC", "ETH", "USDT", "TON", "BNB", "USDC")


async def _lang_code(user_id, fallback=None) -> str:
    user = await DExecute.select_user_all_info(user_id)
    if user is not None and user.lang_code in _messages["message"]:
        return user.lang_code
    return normalize_lang_code(fallback)


def _text(key, lang_code, **fmt) -> str:
    return _messages["message"][lang_code][key].format(**fmt)


def _fmt(amount) -> str:
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return format(dec.normalize(), "f")


def _int_suffix(data: str, prefix: str) -> int | None:
    try:
        return int(data[len(prefix) :])
    except (TypeError, ValueError):
        return None


async def invoice_link(code: str) -> str:
    """Deep link for an invoice; falls back to the raw IV payload if the
    bot username cannot be resolved (payment by code still works)."""
    global _bot_username
    if _bot_username is None:
        try:
            _bot_username = (await bot.me()).username or ""
        except Exception:
            logger.debug("Could not resolve bot username for invoice link")
            _bot_username = ""
    if _bot_username:
        return f"https://t.me/{_bot_username}?start=IV{code}"
    return f"IV{code}"


def extract_invoice_code(text: str) -> str:
    """Pull an invoice code out of a pasted link or a bare code."""
    raw = (text or "").strip()
    match = re.search(r"(?:start=)?IV([A-Za-z0-9_-]{8,})", raw)
    if match:
        return match.group(1).strip()
    return raw.split()[0] if raw.split() else ""


async def _share_url(inv, lang_code) -> str | None:
    link = await invoice_link(inv.code)
    if not link.startswith("http"):
        return None
    share_text = _text("invoice_share_text", lang_code, amount=_fmt(inv.amount_usd))
    return (
        "https://t.me/share/url"
        f"?url={quote(link, safe='')}&text={quote(share_text, safe='')}"
    )


async def _display_name(user_id, lang_code, anonymous=False) -> str:
    if anonymous:
        return _text("invoice_payer_anonymous", lang_code)
    user = await DExecute.select_user_all_info(user_id)
    if user is not None:
        if user.username:
            username = str(user.username).lstrip("@")
            return "@" + escape(username)
        name = " ".join(part for part in (user.name, user.lastname) if part).strip()
        if name:
            return escape(name)
    return str(user_id)


def _parse_invoice_amount(raw: str) -> Decimal | None:
    cleaned = (raw or "").strip().replace(",", ".").replace(" ", "").replace("\xa0", "")
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0 or amount > _MAX_INVOICE_AMOUNT_USD:
        return None
    if amount.as_tuple().exponent < -2:
        return None
    return amount.quantize(_CENT)


def _coin_sort_key(coin: str):
    try:
        return (_PREFERRED_COIN_ORDER.index(coin), coin)
    except ValueError:
        return (len(_PREFERRED_COIN_ORDER), coin)


async def _rates_map() -> dict:
    rates = {}
    for symbol, price in await DExecute.select_all_crypto_rates() or []:
        price_dec = _to_decimal(price)
        if price_dec is not None and price_dec > 0:
            rates[str(symbol).upper()] = price_dec
    return rates


def _rate_for(coin: str, rates: dict) -> Decimal | None:
    coin = str(coin or "").upper()
    if coin == "USDT":
        return Decimal("1")
    return rates.get(f"{coin}USDT")


def _required_amount(amount_usd, rate) -> Decimal:
    amount_dec = _to_decimal(amount_usd) or Decimal("0")
    rate_dec = _to_decimal(rate) or Decimal("1")
    return (amount_dec / rate_dec).quantize(_COIN_QUANTUM, rounding=ROUND_UP)


async def _payable_options(user_id, amount_usd) -> list:
    """[(coin, required, balance)] the payer can actually cover, best
    coins first. A coin needs a positive balance and a stored rate."""
    rates = await _rates_map()
    options = []
    for coin, balance in await DExecute.select_all_balances(user_id) or []:
        coin = str(coin or "").upper()
        balance_dec = _to_decimal(balance)
        if not coin or balance_dec is None or balance_dec <= 0:
            continue
        rate = _rate_for(coin, rates)
        if rate is None:
            continue
        required = _required_amount(amount_usd, rate)
        if balance_dec >= required:
            options.append((coin, required, balance_dec))
    options.sort(key=lambda option: _coin_sort_key(option[0]))
    return options


async def _coin_option(user_id, coin, amount_usd):
    """(required, balance, rate) for one coin, or None without a rate."""
    coin = str(coin or "").upper()
    balance_dec = _to_decimal(await DExecute.select_one_balance_user(user_id, coin))
    rate = _rate_for(coin, await _rates_map())
    if rate is None:
        return None
    return _required_amount(amount_usd, rate), balance_dec or Decimal("0"), rate


async def _payable_coin_names() -> list:
    candidates = [
        str(coin).upper()
        for coin in (await DExecute.select_listing_crypto() or [])
        if coin
    ]
    if not candidates:
        candidates = list(coin_registry.WITHDRAW_COINS)
    rates = await _rates_map()
    priced = [coin for coin in candidates if _rate_for(coin, rates) is not None]
    names = priced or candidates
    return sorted(dict.fromkeys(names), key=_coin_sort_key)


async def _owner_view_text(inv, lang_code) -> str:
    return _text(
        "invoice_view_owner",
        lang_code,
        invoice=inv.id,
        amount=_fmt(inv.amount_usd),
        coins=", ".join(await _payable_coin_names()),
        link=await invoice_link(inv.code),
    )


async def _owner_keyboard(inv, lang_code):
    if inv.status != INVOICE_ACTIVE:
        return ikb.invoice_back_keyboard(lang_code, "invoice_list_1")
    return ikb.invoice_owner_keyboard(
        lang_code, inv, share_url=await _share_url(inv, lang_code)
    )


async def _render_owner_view(target, user_id, invoice_id, lang_code, edit=False):
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != user_id:
        return None
    text = await _owner_view_text(inv, lang_code)
    markup = await _owner_keyboard(inv, lang_code)
    if edit:
        await target.message.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)
    return inv


def _type_label(lang_code, invoice_type) -> str:
    key = (
        "invoice_type_once_btn"
        if invoice_type == INVOICE_ONCE
        else "invoice_type_multi_btn"
    )
    return _messages["button"][lang_code][key]


@router.callback_query(F.data == "invoices_menu")
async def invoices_menu(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await call.message.edit_text(
        _text("invoices_menu_title", lang_code),
        reply_markup=ikb.invoices_menu_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data == "invoice_create")
async def invoice_create(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await call.message.edit_text(
        _text("invoice_type_title", lang_code),
        reply_markup=ikb.invoice_type_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data.startswith("invoice_type_"))
async def invoice_type_chosen(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_type = call.data[len("invoice_type_") :]
    if invoice_type not in (INVOICE_ONCE, "multi"):
        await call.answer(_text("invoice_session_expired", lang_code), show_alert=True)
        return
    await state.update_data(
        invoice_type=invoice_type,
        amount_usd=None,
        idempotency_key=uuid.uuid4().hex,
    )
    await state.set_state(InvoiceCreate.amount)
    await call.message.edit_text(
        _text("invoice_enter_amount", lang_code),
        reply_markup=ikb.invoice_back_keyboard(lang_code, "invoices_menu"),
    )
    await call.answer()


@router.message(StateFilter(InvoiceCreate.amount))
async def invoice_amount_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    amount = _parse_invoice_amount(message.text or "")
    if amount is None:
        await message.answer(_text("invoice_invalid_amount", lang_code))
        return
    await state.update_data(amount_usd=str(amount))
    await state.set_state(InvoiceCreate.confirm)
    data = await state.get_data()
    await message.answer(
        _text(
            "invoice_confirm_text",
            lang_code,
            type=_type_label(lang_code, data.get("invoice_type")),
            amount=_fmt(amount),
        ),
        reply_markup=ikb.invoice_create_confirm_keyboard(lang_code),
    )


@router.message(StateFilter(InvoiceCreate.confirm))
async def invoice_create_confirm_input(message: types.Message):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    await message.answer(_text("invoice_session_expired", lang_code))


@router.callback_query(F.data == "invoice_confirm_create")
async def invoice_confirm_create(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    data = await state.get_data()
    invoice_type = data.get("invoice_type")
    amount = _to_decimal(data.get("amount_usd"))
    if invoice_type not in (INVOICE_ONCE, "multi") or amount is None:
        await call.answer(_text("invoice_session_expired", lang_code), show_alert=True)
        return
    info = await DExecute.create_invoice(
        call.from_user.id,
        invoice_type,
        amount,
        idempotency_key=data.get("idempotency_key") or uuid.uuid4().hex,
    )
    await state.clear()
    if info is None:
        await call.answer(_text("invoice_invalid_amount", lang_code), show_alert=True)
        return
    await call.message.edit_text(
        _text(
            "invoice_created",
            lang_code,
            invoice=info.id,
            amount=_fmt(info.amount_usd),
            link=await invoice_link(info.code),
            code=info.code,
        ),
        reply_markup=await _owner_keyboard(info, lang_code),
    )
    await call.answer()


async def _render_invoice_list(target, user_id, lang_code, page, edit=False):
    invoices = [
        inv
        for inv in (await DExecute.select_user_invoices(user_id) or [])
        if inv.status == INVOICE_ACTIVE
    ]
    if not invoices:
        text = _text("invoice_list_empty", lang_code)
        markup = ikb.invoices_menu_keyboard(lang_code)
    else:
        page_items, page, total_pages = paginate(invoices, page)
        text = _text("invoice_list_title", lang_code)
        markup = ikb.invoice_list_keyboard(lang_code, page_items, page, total_pages)
    if edit:
        await target.message.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("invoice_list_"))
async def invoice_list(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    page = _int_suffix(call.data, "invoice_list_") or 1
    await _render_invoice_list(call, call.from_user.id, lang_code, page, edit=True)
    await call.answer()


@router.callback_query(F.data.startswith("invoicePage_"))
async def invoice_page(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    page = _int_suffix(call.data, "invoicePage_") or 1
    await _render_invoice_list(call, call.from_user.id, lang_code, page, edit=True)
    await call.answer()


@router.callback_query(F.data.startswith("invoice_view_"))
async def invoice_view(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_view_")
    rendered = await _render_owner_view(
        call, call.from_user.id, invoice_id, lang_code, edit=True
    )
    if rendered is None:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    await call.answer()


@router.callback_query(F.data.startswith("invoice_perms_"))
async def invoice_permissions(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_perms_")
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != call.from_user.id:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    await call.message.edit_text(
        _text("invoice_permissions_text", lang_code),
        reply_markup=ikb.invoice_permissions_keyboard(lang_code, inv),
    )
    await call.answer()


@router.callback_query(F.data.startswith("invoice_perm_comments_"))
async def invoice_perm_comments_toggle(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_perm_comments_")
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != call.from_user.id:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    updated = await DExecute.set_invoice_permissions(
        inv.id, call.from_user.id, comments_enabled=not inv.comments_enabled
    )
    if updated is None:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    await call.message.edit_text(
        _text("invoice_permissions_text", lang_code),
        reply_markup=ikb.invoice_permissions_keyboard(lang_code, updated),
    )
    await call.answer()


@router.callback_query(F.data.startswith("invoice_perm_anon_"))
async def invoice_perm_anon_toggle(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_perm_anon_")
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != call.from_user.id:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    updated = await DExecute.set_invoice_permissions(
        inv.id, call.from_user.id, anonymous_allowed=not inv.anonymous_allowed
    )
    if updated is None:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    await call.message.edit_text(
        _text("invoice_permissions_text", lang_code),
        reply_markup=ikb.invoice_permissions_keyboard(lang_code, updated),
    )
    await call.answer()


@router.callback_query(F.data.startswith("invoice_hidden_"))
async def invoice_hidden_toggle(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_hidden_")
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != call.from_user.id:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    if inv.hidden_message_enabled:
        await state.clear()
        updated = await DExecute.set_invoice_hidden_message(
            inv.id, call.from_user.id, enabled=False
        )
        if updated is None:
            await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
            return
        await _render_owner_view(call, call.from_user.id, inv.id, lang_code, edit=True)
        await call.answer()
        return
    await state.set_state(InvoiceEdit.hidden_message)
    await state.update_data(invoice_id=inv.id)
    await call.message.edit_text(
        _text("invoice_hidden_prompt", lang_code),
        reply_markup=ikb.invoice_back_keyboard(lang_code, f"invoice_view_{inv.id}"),
    )
    await call.answer()


@router.message(StateFilter(InvoiceEdit.hidden_message))
async def invoice_hidden_message_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    data = await state.get_data()
    invoice_id = data.get("invoice_id")
    hidden_message = (message.text or "").strip()
    if not invoice_id or not hidden_message:
        await message.answer(_text("invoice_hidden_prompt", lang_code))
        return
    updated = await DExecute.set_invoice_hidden_message(
        invoice_id,
        message.from_user.id,
        enabled=True,
        message=hidden_message,
    )
    await state.clear()
    if updated is None:
        await message.answer(_text("invoice_not_found", lang_code))
        return
    rendered = await _render_owner_view(
        message, message.from_user.id, invoice_id, lang_code, edit=False
    )
    if rendered is None:
        await message.answer(_text("invoice_not_found", lang_code))


@router.callback_query(F.data.startswith("invoice_deleteConfirm_"))
async def invoice_delete_confirm_action(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_deleteConfirm_")
    result, info = await DExecute.delete_invoice(invoice_id, call.from_user.id)
    if result == "ok" and info is not None:
        await call.message.edit_text(
            _text("invoice_deleted", lang_code, invoice=info.id),
            reply_markup=ikb.invoice_back_keyboard(lang_code, "invoice_list_1"),
        )
    elif result in ("already_paid", "already_cancelled"):
        await call.answer(
            _text("invoice_delete_unavailable", lang_code), show_alert=True
        )
        return
    else:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    await call.answer()


@router.callback_query(F.data.startswith("invoice_delete_"))
async def invoice_delete_prompt(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_delete_")
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != call.from_user.id:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    if inv.status != INVOICE_ACTIVE:
        await call.answer(
            _text("invoice_delete_unavailable", lang_code), show_alert=True
        )
        return
    await call.message.edit_text(
        _text("invoice_delete_confirm", lang_code, invoice=inv.id),
        reply_markup=ikb.invoice_delete_confirm_keyboard(lang_code, inv.id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("invoice_qr_"))
async def invoice_qr(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_qr_")
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != call.from_user.id:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    link = await invoice_link(inv.code)
    try:
        import qrcode
    except ImportError:
        await call.message.answer(link)
        await call.answer()
        return
    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(link)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    await call.message.answer_photo(
        BufferedInputFile(buffer.getvalue(), filename=f"invoice-{inv.id}.png"),
        caption=_text("invoice_qr_caption", lang_code, invoice=inv.id, link=link),
    )
    await call.answer()


@router.callback_query(F.data.startswith("invoice_share_"))
async def invoice_share_fallback(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    invoice_id = _int_suffix(call.data, "invoice_share_")
    inv = await DExecute.select_invoice(invoice_id) if invoice_id else None
    if inv is None or inv.id_user != call.from_user.id:
        await call.answer(_text("invoice_not_found", lang_code), show_alert=True)
        return
    share_text = _text("invoice_share_text", lang_code, amount=_fmt(inv.amount_usd))
    await call.message.answer(
        f"{share_text}\n{await invoice_link(inv.code)}",
        reply_markup=ikb.invoice_back_keyboard(lang_code, f"invoice_view_{inv.id}"),
    )
    await call.answer()


def _payable_guard_alert(inv, user_id) -> str | None:
    if inv is None:
        return "invoice_not_found"
    if inv.id_user == user_id:
        return "invoice_own"
    if inv.status == "paid":
        return "invoice_already_paid"
    if inv.status == "cancelled":
        return "invoice_gone"
    if inv.status != INVOICE_ACTIVE:
        return "invoice_not_found"
    return None


async def _preview_text(inv, lang_code) -> str:
    return _text(
        "invoice_pay_preview",
        lang_code,
        invoice=inv.id,
        owner=await _display_name(inv.id_user, lang_code),
        amount=_fmt(inv.amount_usd),
    )


async def show_invoice_preview(
    message, code, lang_code, user_id, state: FSMContext | None = None
):
    """Answer a `/start IV<code>` deep-link hit with the pay screen."""
    inv = await DExecute.select_invoice_by_code(code)
    if inv is None:
        return await message.answer(_text("invoice_not_found", lang_code))
    if inv.id_user == user_id:
        return await message.answer(
            _text("invoice_own", lang_code),
            reply_markup=ikb.invoice_back_keyboard(lang_code, "invoices_menu"),
        )
    if inv.status == "paid":
        return await message.answer(_text("invoice_already_paid", lang_code))
    if inv.status == "cancelled":
        return await message.answer(_text("invoice_gone", lang_code))
    if inv.status != INVOICE_ACTIVE:
        return await message.answer(_text("invoice_not_found", lang_code))

    is_anonymous = False
    if state is not None:
        await state.clear()
        await state.update_data(
            invoice_code=inv.code,
            invoice_id=inv.id,
            is_anonymous=False,
            idempotency_key=uuid.uuid4().hex,
        )
    return await message.answer(
        await _preview_text(inv, lang_code),
        reply_markup=ikb.invoice_preview_keyboard(
            lang_code, inv, is_anonymous=is_anonymous
        ),
    )


@router.callback_query(F.data.startswith("invoice_anon_toggle_"))
async def invoice_anon_toggle(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    code = call.data[len("invoice_anon_toggle_") :]
    inv = await DExecute.select_invoice_by_code(code)
    alert_key = _payable_guard_alert(inv, call.from_user.id)
    if alert_key:
        await call.answer(_text(alert_key, lang_code), show_alert=True)
        return
    data = await state.get_data()
    is_anonymous = not bool(data.get("is_anonymous"))
    if is_anonymous and not inv.anonymous_allowed:
        await call.answer(_text("invoice_anon_not_allowed", lang_code), show_alert=True)
        return
    await state.update_data(
        invoice_code=inv.code,
        invoice_id=inv.id,
        is_anonymous=is_anonymous,
        idempotency_key=data.get("idempotency_key") or uuid.uuid4().hex,
    )
    await call.message.edit_text(
        await _preview_text(inv, lang_code),
        reply_markup=ikb.invoice_preview_keyboard(
            lang_code, inv, is_anonymous=is_anonymous
        ),
    )
    await call.answer()


@router.callback_query(F.data.startswith("invoice_paycode_"))
async def invoice_pay_start(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    code = call.data[len("invoice_paycode_") :]
    inv = await DExecute.select_invoice_by_code(code)
    alert_key = _payable_guard_alert(inv, call.from_user.id)
    if alert_key:
        await call.answer(_text(alert_key, lang_code), show_alert=True)
        return

    data = await state.get_data()
    is_anonymous = bool(data.get("is_anonymous")) and inv.anonymous_allowed
    await state.clear()
    await state.update_data(
        invoice_code=inv.code,
        invoice_id=inv.id,
        is_anonymous=is_anonymous,
        idempotency_key=uuid.uuid4().hex,
    )

    options = await _payable_options(call.from_user.id, inv.amount_usd)
    if not options:
        await call.message.edit_text(
            _text("invoice_no_coins", lang_code),
            reply_markup=ikb.invoice_back_keyboard(lang_code, "invoices_menu"),
        )
    else:
        await call.message.edit_text(
            _text(
                "invoice_choose_coin",
                lang_code,
                amount=_fmt(inv.amount_usd),
            ),
            reply_markup=ikb.invoice_pay_coins_keyboard(lang_code, options),
        )
    await call.answer()


@router.callback_query(F.data == "invoice_pay_cancel")
async def invoice_pay_cancel(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await call.message.edit_text(
        _text("invoices_menu_title", lang_code),
        reply_markup=ikb.invoices_menu_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data == "invoice_pay_menu")
async def invoice_pay_menu(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await state.set_state(InvoiceActivate.code)
    await call.message.edit_text(
        _text("invoice_enter_code", lang_code),
        reply_markup=ikb.invoice_back_keyboard(lang_code, "invoices_menu"),
    )
    await call.answer()


@router.message(StateFilter(InvoiceActivate.code))
async def invoice_code_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    code = extract_invoice_code(message.text or "")
    inv = await DExecute.select_invoice_by_code(code) if code else None
    if inv is None:
        await message.answer(_text("invoice_invalid_code", lang_code))
        return
    await show_invoice_preview(
        message, inv.code, lang_code, message.from_user.id, state=state
    )


def _pay_confirm_text(inv, data, lang_code, amount_coin, coin) -> str:
    text = _text(
        "invoice_pay_confirm_text",
        lang_code,
        invoice=inv.id,
        amount=_fmt(inv.amount_usd),
        amount_coin=_fmt(amount_coin),
        coin=coin,
    )
    comment = (data.get("comment") or "").strip()
    if inv.comments_enabled and comment:
        text += "\n" + _text(
            "invoice_confirm_comment_line", lang_code, comment=escape(comment)
        )
    if data.get("is_anonymous"):
        text += "\n" + _text("invoice_confirm_anonymous_line", lang_code)
    return text


async def _render_pay_confirm(target, inv, data, lang_code, amount_coin, coin, edit):
    text = _pay_confirm_text(inv, data, lang_code, amount_coin, coin)
    markup = ikb.invoice_pay_confirm_keyboard(lang_code, amount_coin, coin)
    if edit:
        await target.message.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("invoice_coin_"))
async def invoice_coin_chosen(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    coin = call.data[len("invoice_coin_") :].upper()
    data = await state.get_data()
    code = data.get("invoice_code") or ""
    inv = await DExecute.select_invoice_by_code(code) if code else None
    if inv is None:
        await call.answer(_text("invoice_session_expired", lang_code), show_alert=True)
        return
    alert_key = _payable_guard_alert(inv, call.from_user.id)
    if alert_key:
        await call.answer(_text(alert_key, lang_code), show_alert=True)
        return
    is_anonymous = bool(data.get("is_anonymous"))
    if is_anonymous and not inv.anonymous_allowed:
        await call.answer(_text("invoice_anon_not_allowed", lang_code), show_alert=True)
        return

    option = await _coin_option(call.from_user.id, coin, inv.amount_usd)
    if option is None:
        await call.answer(_text("invoice_no_coins", lang_code), show_alert=True)
        return
    required, balance, rate = option
    if balance < required:
        await call.answer(
            _text(
                "invoice_pay_insufficient",
                lang_code,
                amount=_fmt(required),
                coin=coin,
            ),
            show_alert=True,
        )
        return

    await state.update_data(
        coin=coin,
        amount_coin=str(required),
        rate=str(rate),
        comment=None,
        idempotency_key=data.get("idempotency_key") or uuid.uuid4().hex,
    )
    data = await state.get_data()
    if inv.comments_enabled:
        await state.set_state(InvoicePay.comment)
        await call.message.edit_text(
            _text("invoice_comment_prompt", lang_code),
            reply_markup=ikb.invoice_comment_keyboard(lang_code),
        )
    else:
        await state.set_state(InvoicePay.confirm)
        await _render_pay_confirm(call, inv, data, lang_code, required, coin, edit=True)
    await call.answer()


@router.callback_query(F.data == "invoice_comment_skip")
async def invoice_comment_skip(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    data = await state.get_data()
    code = data.get("invoice_code") or ""
    coin = data.get("coin") or ""
    inv = await DExecute.select_invoice_by_code(code) if code else None
    amount_coin = _to_decimal(data.get("amount_coin"))
    if inv is None or not coin or amount_coin is None:
        await call.answer(_text("invoice_session_expired", lang_code), show_alert=True)
        return
    await state.update_data(comment=None)
    await state.set_state(InvoicePay.confirm)
    data = await state.get_data()
    await _render_pay_confirm(call, inv, data, lang_code, amount_coin, coin, edit=True)
    await call.answer()


@router.message(StateFilter(InvoicePay.comment))
async def invoice_comment_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    comment = (message.text or "").strip()
    if len(comment) > _COMMENT_MAX_LENGTH:
        await message.answer(_text("invoice_comment_too_long", lang_code))
        return
    data = await state.get_data()
    code = data.get("invoice_code") or ""
    coin = data.get("coin") or ""
    inv = await DExecute.select_invoice_by_code(code) if code else None
    amount_coin = _to_decimal(data.get("amount_coin"))
    if inv is None or not coin or amount_coin is None:
        await state.clear()
        await message.answer(_text("invoice_session_expired", lang_code))
        return
    await state.update_data(comment=comment or None)
    await state.set_state(InvoicePay.confirm)
    data = await state.get_data()
    await _render_pay_confirm(
        message, inv, data, lang_code, amount_coin, coin, edit=False
    )


@router.message(StateFilter(InvoicePay.confirm))
async def invoice_pay_confirm_input(message: types.Message):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    await message.answer(_text("invoice_session_expired", lang_code))


async def _notify_owner_paid(inv, payment) -> None:
    owner_lang = await _lang_code(inv.id_user)
    payer = await _display_name(
        payment.payer_id, owner_lang, anonymous=bool(payment.is_anonymous)
    )
    text = _text(
        "invoice_owner_notified",
        owner_lang,
        invoice=inv.id,
        amount=_fmt(inv.amount_usd),
        amount_coin=_fmt(payment.amount),
        coin=payment.coin,
        payer=payer,
    )
    if payment.comment:
        text += "\n" + _text(
            "invoice_confirm_comment_line",
            owner_lang,
            comment=escape(payment.comment),
        )
    try:
        await bot.send_message(inv.id_user, text)
    except Exception:
        logger.debug(
            "Creator notification for paid invoice %s failed",
            inv.id,
            exc_info=True,
        )


@router.callback_query(F.data == "invoice_confirm_pay")
async def invoice_confirm_pay(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    data = await state.get_data()
    code = data.get("invoice_code") or ""
    coin = str(data.get("coin") or "").upper()
    inv = await DExecute.select_invoice_by_code(code) if code else None
    if inv is None or not coin:
        await call.answer(_text("invoice_session_expired", lang_code), show_alert=True)
        return

    # Re-price at confirmation time so the debit matches the invoice's
    # USD total at the current stored rate, not a stale earlier quote.
    option = await _coin_option(call.from_user.id, coin, inv.amount_usd)
    if option is None:
        await call.answer(_text("invoice_no_coins", lang_code), show_alert=True)
        return
    required, balance, _rate = option
    if balance < required:
        await call.answer(
            _text(
                "invoice_pay_insufficient",
                lang_code,
                amount=_fmt(required),
                coin=coin,
            ),
            show_alert=True,
        )
        return

    comment = (data.get("comment") or "").strip() or None
    if not inv.comments_enabled:
        comment = None
    result, paid_inv, payment = await DExecute.pay_invoice(
        inv.code,
        call.from_user.id,
        coin,
        required,
        idempotency_key=data.get("idempotency_key") or uuid.uuid4().hex,
        comment=comment,
        is_anonymous=bool(data.get("is_anonymous")),
    )

    if result == "ok" and paid_inv is not None and payment is not None:
        await state.clear()
        await call.message.edit_text(
            _text(
                "invoice_paid_success",
                lang_code,
                invoice=paid_inv.id,
                amount_coin=_fmt(payment.amount),
                coin=payment.coin,
                amount=_fmt(paid_inv.amount_usd),
            ),
            reply_markup=ikb.invoice_back_keyboard(lang_code, "invoices_menu"),
        )
        await call.answer()
        if paid_inv.hidden_message_enabled and paid_inv.hidden_message:
            await call.message.answer(
                _text("invoice_hidden_message_title", lang_code)
                + "\n\n"
                + escape(paid_inv.hidden_message)
            )
        await _notify_owner_paid(paid_inv, payment)
        return

    if result == "insufficient":
        await call.answer(
            _text(
                "invoice_pay_insufficient",
                lang_code,
                amount=_fmt(required),
                coin=coin,
            ),
            show_alert=True,
        )
        return

    alert_key = {
        "own": "invoice_own",
        "already_paid": "invoice_already_paid",
        "cancelled": "invoice_gone",
        "anonymous_not_allowed": "invoice_anon_not_allowed",
    }.get(result, "invoice_not_found")
    if result in ("already_paid", "cancelled"):
        await state.clear()
        await call.message.edit_text(
            _text(alert_key, lang_code),
            reply_markup=ikb.invoice_back_keyboard(lang_code, "invoices_menu"),
        )
        await call.answer()
        return
    await call.answer(_text(alert_key, lang_code), show_alert=True)
