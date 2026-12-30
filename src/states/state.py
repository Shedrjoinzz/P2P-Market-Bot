from contextlib import asynccontextmanager

from aiogram.fsm.state import State, StatesGroup


@asynccontextmanager
async def fsm_data(state):
    """aiogram 3 replacement for the v2 ``state.proxy()`` pattern.

    Loads the FSM data dict, yields it for mutation, and saves it back
    on exit -- including early return/exception exits, matching v2
    proxy semantics exactly (handlers rely on writes persisting even
    when the block returns early).
    """
    data = await state.get_data()
    try:
        yield data
    finally:
        await state.set_data(data)


class AdvertisementState(StatesGroup):
    id_user = State()
    type_add = State()
    crypto = State()
    currency = State()
    crypto_rates = State()
    count = State()
    limit_deals = State()  # list deals limit
    payment_method = State()
    amount_time = State()
    terms = State()
    date = State()
    advertisement = State()
    status = State()


class Payments(StatesGroup):
    currency = State()
    payment = State()
    _type = State()
    data = State()
    title = State()


class EditTitlePayment(StatesGroup):
    id_payment = State()


class EditOfferPrice(StatesGroup):
    id_offer = State()
    new_crypto_rate = State()
    page = State()


class EditOfferVolume(StatesGroup):
    id_offer = State()
    new_crypto_volume = State()
    page = State()


class EditOfferLimit(StatesGroup):
    id_offer = State()
    new_limit_deals = State()
    page = State()


class EditOfferPayment(StatesGroup):
    id_offer = State()
    new_payment = State()
    page = State()


class EditOfferTime(StatesGroup):
    id_offer = State()
    new_time = State()
    page = State()


class MarketFilter(StatesGroup):
    amount = State()


class DealAccept(StatesGroup):
    payment = State()
    amount_mode = State()
    amount = State()


class ReviewState(StatesGroup):
    choose = State()


class Withdraw(StatesGroup):
    amount = State()
    address = State()
    password = State()


class Security(StatesGroup):
    set_password = State()
    set_password_confirm = State()
    change_current = State()
    change_new = State()
    change_confirm = State()
    remove_current = State()


class CheckCreate(StatesGroup):
    amount = State()
    password = State()
    confirm = State()


class CheckActivate(StatesGroup):
    code = State()
    password = State()


class Captcha(StatesGroup):
    answer = State()


class InvoiceCreate(StatesGroup):
    amount = State()
    confirm = State()


class InvoiceActivate(StatesGroup):
    code = State()


class InvoicePay(StatesGroup):
    comment = State()
    confirm = State()


class InvoiceEdit(StatesGroup):
    hidden_message = State()


class Onboarding(StatesGroup):
    language = State()
    terms = State()


class P2PProfile(StatesGroup):
    username = State()
    blacklist_add = State()
