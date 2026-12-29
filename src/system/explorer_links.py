"""Block-explorer deep links and short-address rendering for
withdrawal notifications and wallet screens."""

import html

from src.system.message_system import _messages

_ADDRESS_URLS = {
    "TON": "https://tonscan.org/address/{address}",
    "BTC": "https://mempool.space/address/{address}",
    "LTC": "https://litecoinspace.org/address/{address}",
    "ETH": "https://etherscan.io/address/{address}",
    "TRON": "https://tronscan.org/#/address/{address}",
    "BSC": "https://bscscan.com/address/{address}",
}

_TX_URLS = {
    "TON": "https://tonscan.org/transaction/{txid}",
    "BTC": "https://mempool.space/tx/{txid}",
    "LTC": "https://litecoinspace.org/tx/{txid}",
    "ETH": "https://etherscan.io/tx/{txid}",
    "TRON": "https://tronscan.org/#/transaction/{txid}",
    "BSC": "https://bscscan.com/tx/{txid}",
}


def address_url(network, address):
    template = _ADDRESS_URLS.get(str(network or "").upper())
    if not template or not address:
        return None
    return template.format(address=address)


def tx_url(network, txid):
    template = _TX_URLS.get(str(network or "").upper())
    if not template or not txid:
        return None
    return template.format(txid=txid)


def short_address(address) -> str:
    """Long address -> 'UQDcZOD…GdW2x' style truncation."""
    address = str(address or "")
    if len(address) <= 12:
        return address
    return f"{address[:7]}…{address[-5:]}"


def address_link(network, address) -> str:
    """Shortened address linked to its explorer page (HTML)."""
    label = html.escape(short_address(address))
    url = address_url(network, address)
    if not url:
        return label
    return f'<a href="{html.escape(url, quote=True)}">{label}</a>'


def network_name(network, lang_code) -> str:
    """Human network label for notifications (TON reads 'Тон' in RU)."""
    network = str(network or "").upper()
    if network == "TON":
        return _messages["message"][lang_code].get("network_ton_name", "TON")
    return network
