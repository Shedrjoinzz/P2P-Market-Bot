"""Database gateway facade.

Implementation lives in focused repo modules (users, payments, ads,
orders, listing) sharing pooled-session/ledger helpers from
``_common``. ``DExecute`` re-exports every method through multiple
inheritance; handlers call it directly (the former
``data_processing`` pass-through facade was removed). Methods are
plain functions on the classes (no self),
called via the facade class.
"""

from .ads_repo import AdsRepo
from .checks_repo import ChecksRepo
from .deposits_repo import DepositsRepo
from .invoices_repo import InvoicesRepo
from .listing_repo import ListingRepo
from .model import (
    parse_payment_ids,
)  # noqa: F401  (re-exported; tests import it from here)
from .notification_settings_repo import NotificationSettingsRepo
from .orders_repo import OrdersRepo
from .payments_repo import PaymentsRepo
from .settings_repo import SettingsRepo
from .sweeps_repo import SweepsRepo
from .users_repo import UsersRepo
from .withdrawals_repo import WithdrawalsRepo


class DExecute(
    UsersRepo,
    PaymentsRepo,
    AdsRepo,
    OrdersRepo,
    ListingRepo,
    DepositsRepo,
    WithdrawalsRepo,
    SweepsRepo,
    ChecksRepo,
    SettingsRepo,
    InvoicesRepo,
    NotificationSettingsRepo,
):
    """All DB operations, grouped by aggregate in the *_repo modules."""
