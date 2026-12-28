"""Single source of truth for coin/network routes and their labels.

Deposit routes (which networks a coin can be received on), withdraw
routes, the (coin, network) list shown for the hot/main wallets, and
human-readable network labels all live here instead of being
re-declared in the HD wallet, the keyboards and the handlers.

GRAM is the renamed Toncoin: the coin ticker changed in June 2026,
but the blockchain is still TON, so GRAM deposits live on network
"TON" and there is intentionally no separate TON coin route.
"""

# Deposit routes: coin -> networks (chains) it can be received on.
# Derivation indices are allocated per NETWORK (chain): the ETH and
# USDT-on-ETH routes share one Ethereum address per user.
DEPOSIT_ROUTES: dict[str, tuple[str, ...]] = {
    "BTC": ("BTC",),
    "LTC": ("LTC",),
    "USDT": ("TRON", "ETH"),
    "ETH": ("ETH",),
    "GRAM": ("TON",),
}

# Every (coin, network) pair users can withdraw to (instant payouts
# from the hot wallet). GRAM is deposit-only for now: no broadcast
# path exists yet, so it must not appear here.
ROUTES: tuple[tuple[str, str], ...] = (
    ("BTC", "BTC"),
    ("LTC", "LTC"),
    ("USDT", "TRON"),
    ("USDT", "ETH"),
    ("ETH", "ETH"),
)

# (coin, network) pairs shown on the admin hot/main wallet screens:
# every withdrawable route plus deposit-only GRAM, whose hot/main
# addresses exist so the operator can fund them ahead of withdrawals.
WALLET_ROUTES: tuple[tuple[str, str], ...] = ROUTES + (("GRAM", "TON"),)

# Coins offered in the withdraw picker, in display order.
WITHDRAW_COINS: tuple[str, ...] = ("BTC", "USDT", "ETH", "LTC")

_ROUTE_LABELS: dict[tuple[str, str], str] = {
    ("BTC", "BTC"): "Bitcoin",
    ("LTC", "LTC"): "Litecoin",
    ("USDT", "TRON"): "TRON (TRC-20)",
    ("USDT", "ETH"): "Ethereum (ERC-20)",
    ("ETH", "ETH"): "Ethereum",
    ("GRAM", "TON"): "TON (Gram)",
}


def deposit_networks(coin: str) -> tuple[str, ...]:
    """Networks a coin can be deposited on (empty = unsupported)."""
    return DEPOSIT_ROUTES.get(coin, ())


def withdraw_networks(coin: str) -> tuple[str, ...]:
    """Networks a coin can be withdrawn on, in picker order."""
    return tuple(network for c, network in ROUTES if c == coin)


def withdrawable(coin: str, network: str) -> bool:
    """True if (coin, network) is a supported withdraw route."""
    return (coin, network) in ROUTES


def deposit_label(coin: str, network: str) -> str:
    """Human label for a deposit route, e.g. 'Ethereum (ERC-20)'."""
    return _ROUTE_LABELS.get((coin, network), network)


def withdraw_label(coin: str, network: str) -> str:
    """Picker label for a withdraw route (USDT routes get the long form)."""
    if coin == "USDT":
        return _ROUTE_LABELS.get((coin, network), network)
    return network
