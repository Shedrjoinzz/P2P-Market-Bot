"""Keyboard builders, split by area; this module re-exports everything.

Handlers import ``inline_keyboards as ikb`` and call ``ikb.<builder>``;
the builders live in focused submodules:

- ``_markup``: the ``_MarkupBuilder`` packing shim;
- ``wallet_keyboards``: wallet menu, deposit/withdraw pickers;
- ``menu_keyboards``: main menu, settings, language/currency pickers;
- ``market_keyboards``: market browsing and offer views;
- ``advertisement_keyboards``: create/edit advertisement flow;
- ``payment_keyboards``: payment-method management;
- ``deal_keyboards``: deal execution and order history.
"""

from ._markup import (
    _MarkupBuilder,
)
from .advertisement_keyboards import (
    advertisement_add_payment,
    advertisement_amount_user_max,
    advertisement_limit,
    back_to_offer,
    create_offer_user,
    delete_offer,
    edit_offer_amount_user_max,
    edit_offer_crypto_rate,
    edit_offer_limit,
    edit_offer_payment,
    edit_offer_time,
    select_create_advertisement_cryptocurrency,
    select_create_advertisement_currency,
    select_create_advertisement_currency_rate,
    select_create_advertisement_type,
    select_timer_deals,
)
from .deal_keyboards import (
    deal_offer_view,
    deal_payment_keyboard,
    order_view,
    orders_history,
)
from .market_keyboards import (
    market_buy,
    market_menu,
    market_payment_currency,
    market_sell,
    offers,
    offers_for_deal,
    view_offer,
)
from .menu_keyboards import (
    back_to_menu,
    back_to_setting,
    main_menu,
    onboarding_language_keyboard,
    onboarding_terms_keyboard,
    select_currency_bot,
    select_language_bot,
    setting_menu,
)
from .payment_keyboards import (
    cancel_edit_payment,
    is_delete_payment,
    menu_payment_nav,
    select_advertisement_payment,
    select_all_payment_user,
    select_payments_admin,
    select_sell_payment_method_type,
    skip_add_title_payments,
    state_add_payments_back,
)
from .wallet_keyboards import (
    check_cancel_confirm_keyboard,
    check_claim_keyboard,
    check_coins_keyboard,
    check_confirm_keyboard,
    check_password_keyboard,
    check_view_keyboard,
    checks_list_keyboard,
    checks_menu_keyboard,
    crypto_deposit,
    deposit_network_label,
    select_deposit_network,
    selection_network,
    selection_wallet,
    withdraw_coins_keyboard,
    withdraw_network_label,
    withdraw_networks_keyboard,
)

__all__ = [
    "_MarkupBuilder",
    "withdraw_network_label",
    "check_cancel_confirm_keyboard",
    "check_claim_keyboard",
    "check_coins_keyboard",
    "check_confirm_keyboard",
    "check_password_keyboard",
    "check_view_keyboard",
    "checks_list_keyboard",
    "checks_menu_keyboard",
    "withdraw_coins_keyboard",
    "withdraw_networks_keyboard",
    "crypto_deposit",
    "deposit_network_label",
    "select_deposit_network",
    "selection_wallet",
    "selection_network",
    "main_menu",
    "onboarding_language_keyboard",
    "onboarding_terms_keyboard",
    "back_to_menu",
    "setting_menu",
    "back_to_setting",
    "select_language_bot",
    "select_currency_bot",
    "market_menu",
    "market_payment_currency",
    "market_sell",
    "offers",
    "view_offer",
    "offers_for_deal",
    "market_buy",
    "select_create_advertisement_type",
    "select_create_advertisement_cryptocurrency",
    "select_create_advertisement_currency",
    "select_create_advertisement_currency_rate",
    "advertisement_amount_user_max",
    "advertisement_limit",
    "advertisement_add_payment",
    "select_timer_deals",
    "create_offer_user",
    "edit_offer_crypto_rate",
    "edit_offer_amount_user_max",
    "back_to_offer",
    "edit_offer_limit",
    "edit_offer_payment",
    "edit_offer_time",
    "delete_offer",
    "select_payments_admin",
    "select_all_payment_user",
    "state_add_payments_back",
    "skip_add_title_payments",
    "menu_payment_nav",
    "cancel_edit_payment",
    "is_delete_payment",
    "select_advertisement_payment",
    "select_sell_payment_method_type",
    "deal_offer_view",
    "deal_payment_keyboard",
    "orders_history",
    "order_view",
]
