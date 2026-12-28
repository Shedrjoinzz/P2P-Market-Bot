"""HD deposit-address derivation from a BIP39 master seed.

Deliberately small and dependency-light (pycryptodome only for
RIPEMD-160/Keccak-256 hashes): BIP39 seed stretch (PBKDF2-HMAC-SHA512,
stdlib), BIP32 private child derivation over secp256k1 (affine
arithmetic with ``pow`` inverses -- derivation runs once per
(user, coin) and the address is cached in the DB, so speed is fine),
BECH32 P2WPKH encoding for BTC (BIP84) and Base58Check Tron addresses
(BIP44 coin type 195, 0x41 prefix).

Paths (per-user sequential index, one address per user/coin):
  BTC:  m/84'/0'/0'/0/index        (native segwit)
  TRON: m/44'/195'/0'/0/index

Correctness is pinned by tests against independently generated
vectors (bip-utils 2.14.1 outputs for the canonical test mnemonic).
"""

import hashlib
import hmac
import logging
import secrets
import unicodedata

from Crypto.Hash import RIPEMD160, keccak

from src.settings.config import HD_WALLET_SEED
from src.system.coin_registry import DEPOSIT_ROUTES

logger = logging.getLogger(__name__)

_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)
_HARDENED = 0x80000000

_B32_HMAC_KEY = b"Bitcoin seed"


def seed_from_mnemonic(mnemonic: str) -> bytes:
    """Stretch a BIP39 mnemonic to the 64-byte seed (empty passphrase)."""
    words = unicodedata.normalize("NFKD", mnemonic).split()
    if len(words) not in (12, 15, 18, 21, 24):
        raise ValueError(f"mnemonic must have 12/15/18/21/24 words, got {len(words)}")
    password = " ".join(words).encode("utf-8")
    salt = unicodedata.normalize("NFKD", "mnemonic").encode("utf-8")
    return hashlib.pbkdf2_hmac("sha512", password, salt, 2048, dklen=64)


def _point_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        lam = (3 * x1 * x1) * pow(2 * y1, -1, _P) % _P
    else:
        lam = (y2 - y1) * pow((x2 - x1) % _P, -1, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    y3 = (lam * (x1 - x3) - y1) % _P
    return x3, y3


def _point_mul(k: int, point=_G):
    result = None
    addend = point
    while k:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


def _ser_p(priv: int) -> bytes:
    """Compressed secp256k1 public key for a private scalar."""
    x, y = _point_mul(priv)
    return bytes([0x02 | (y & 1)]) + x.to_bytes(32, "big")


def _master_key(seed: bytes):
    digest = hmac.new(_B32_HMAC_KEY, seed, hashlib.sha512).digest()
    return int.from_bytes(digest[:32], "big"), digest[32:]


def _ckd_priv(priv: int, chain: bytes, index: int):
    if index >= _HARDENED:
        data = b"\x00" + priv.to_bytes(32, "big") + index.to_bytes(4, "big")
    else:
        data = _ser_p(priv) + index.to_bytes(4, "big")
    digest = hmac.new(chain, data, hashlib.sha512).digest()
    child = (int.from_bytes(digest[:32], "big") + priv) % _N
    if child == 0 or int.from_bytes(digest[:32], "big") >= _N:
        # Astronomically unlikely (BIP32 says skip to next index);
        # fail loudly instead of silently deriving a wrong key.
        raise ValueError("invalid BIP32 child key")
    return child, digest[32:]


def derive_priv(seed: bytes, path) -> int:
    """Derive the private key for a BIP32 path of integer levels."""
    priv, chain = _master_key(seed)
    for index in path:
        priv, chain = _ckd_priv(priv, chain, index)
    return priv


def _hash160(data: bytes) -> bytes:
    return RIPEMD160.new(hashlib.sha256(data).digest()).digest()


_BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32_polymod(values) -> int:
    chk = 1
    for v in values:
        b = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i, gen in enumerate(
            (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
        ):
            if (b >> i) & 1:
                chk ^= gen
    return chk


def _bech32_convertbits(data, frombits, tobits):
    acc = 0
    bits = 0
    out = []
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & ((1 << tobits) - 1))
    return out


def _bech32_encode(hrp: str, data) -> str:
    hrp_expand = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    checksum = _bech32_polymod(hrp_expand + list(data) + [0] * 6) ^ 1
    checksum = [(checksum >> (5 * (5 - i))) & 31 for i in range(6)]
    return hrp + "1" + "".join(_BECH32_CHARSET[d] for d in list(data) + checksum)


def _btc_address(priv: int) -> str:
    """BIP84 native-segwit P2WPKH address (bc1q...)."""
    payload = _hash160(_ser_p(priv))
    witprog = _bech32_convertbits(payload, 8, 5)
    return _bech32_encode("bc", [0] + witprog)


_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _base58check(payload: bytes) -> str:
    checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    data = payload + checksum
    num = int.from_bytes(data, "big")
    chars = []
    while num:
        num, rem = divmod(num, 58)
        chars.append(_B58_ALPHABET[rem])
    pad = len(data) - len(data.lstrip(b"\x00"))
    return "1" * pad + "".join(reversed(chars))


def _tron_address(priv: int) -> str:
    """Tron address: 0x41 || keccak256(uncompressed pubkey)[-20:], base58check."""
    x, y = _point_mul(priv)
    pub = x.to_bytes(32, "big") + y.to_bytes(32, "big")
    addr20 = keccak.new(digest_bits=256).update(pub).digest()[-20:]
    return _base58check(b"\x41" + addr20)


def btc_deposit_address(seed: bytes, index: int, account: int = 0) -> str:
    """P2WPKH address at m/84'/0'/account'/0/index."""
    path = [
        84 | _HARDENED,
        0 | _HARDENED,
        account | _HARDENED,
        0,
        index,
    ]
    return _btc_address(derive_priv(seed, path))


def _eth_address(priv: int) -> str:
    """Ethereum address: 0x || keccak256(uncompressed pubkey)[-20:]."""
    x, y = _point_mul(priv)
    pub = x.to_bytes(32, "big") + y.to_bytes(32, "big")
    return "0x" + keccak.new(digest_bits=256).update(pub).digest()[-20:].hex()


def eth_deposit_address(seed: bytes, index: int, account: int = 0) -> str:
    """Ethereum address at m/44'/60'/account'/0/index (lowercase hex)."""
    path = [
        44 | _HARDENED,
        60 | _HARDENED,
        account | _HARDENED,
        0,
        index,
    ]
    return _eth_address(derive_priv(seed, path))


def tron_deposit_address(seed: bytes, index: int, account: int = 0) -> str:
    """Tron address at m/44'/195'/account'/0/index."""
    path = [
        44 | _HARDENED,
        195 | _HARDENED,
        account | _HARDENED,
        0,
        index,
    ]
    return _tron_address(derive_priv(seed, path))


def secp256k1_pubkey(priv: int, compressed: bool = True) -> bytes:
    """Encoded secp256k1 public key for a private scalar."""
    if compressed:
        return _ser_p(priv)
    x, y = _point_mul(priv)
    return b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def sign_digest(priv: int, digest: bytes):
    """ECDSA-sign a 32-byte digest; return (r, s, recovery_id) low-s.

    Ephemeral k from the OS CSPRNG (``secrets``); recovery id lets
    Ethereum/Tron verifiers recover the signer. Used for withdrawal
    signing (BTC segwit via DER encoding by the caller, Tron raw
    signatures, Ethereum EIP-155).
    """
    z = int.from_bytes(digest, "big")
    k = secrets.randbelow(_N - 1) + 1
    rx, ry = _point_mul(k)
    r = rx % _N
    recid = (ry & 1) | (2 if rx >= _N else 0)
    s = (pow(k, -1, _N) * (z + r * priv)) % _N
    if s > _N // 2:
        s = _N - s
        recid ^= 1
    return r, s, recid


# DEPOSIT_ROUTES is re-exported from coin_registry (imported above):
# derivation dispatch below and legacy importers rely on it here.


def deposit_networks(coin: str) -> tuple:
    """Networks a coin can be deposited on (empty = unsupported)."""
    return DEPOSIT_ROUTES.get(coin, ())


# BIP44 accounts: 0 = user deposit addresses, 1 = the single hot
# wallet withdrawals are sent from, 2 = the main (consolidation)
# wallet sweeps move user funds into. Never mix the spaces.
HOT_ACCOUNT = 1
MAIN_ACCOUNT = 2

_HOT_PATHS = {
    "BTC": [84 | _HARDENED, 0 | _HARDENED, HOT_ACCOUNT | _HARDENED, 0, 0],
    "TRON": [44 | _HARDENED, 195 | _HARDENED, HOT_ACCOUNT | _HARDENED, 0, 0],
    "ETH": [44 | _HARDENED, 60 | _HARDENED, HOT_ACCOUNT | _HARDENED, 0, 0],
}

_MAIN_PATHS = {
    "BTC": [84 | _HARDENED, 0 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
    "TRON": [44 | _HARDENED, 195 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
    "ETH": [44 | _HARDENED, 60 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
}

# User-account (account 0) path templates; the last element is the index.
_USER_PATHS = {
    "BTC": [84 | _HARDENED, 0 | _HARDENED, 0 | _HARDENED, 0],
    "TRON": [44 | _HARDENED, 195 | _HARDENED, 0 | _HARDENED, 0],
    "ETH": [44 | _HARDENED, 60 | _HARDENED, 0 | _HARDENED, 0],
}


class HdWallet:
    """Derives per-user deposit addresses from the master mnemonic."""

    def __init__(self, mnemonic: str):
        self._seed = seed_from_mnemonic(mnemonic)

    def address(self, coin: str, network: str, index: int) -> str:
        """Address for a (coin, network) route at a chain allocation index."""
        if (coin, network) == ("BTC", "BTC"):
            return btc_deposit_address(self._seed, index)
        if (coin, network) == ("USDT", "TRON"):
            return tron_deposit_address(self._seed, index)
        if network == "ETH" and coin in ("ETH", "USDT"):
            return eth_deposit_address(self._seed, index)
        raise ValueError(f"unsupported deposit route: {coin} on {network}")

    def hot_privkey(self, network: str) -> int:
        """Private key of the single hot wallet on a chain (for signing)."""
        return derive_priv(self._seed, _HOT_PATHS[network])

    def hot_address(self, coin: str, network: str) -> str:
        """The hot wallet address withdrawals are sent from."""
        priv = self.hot_privkey(network)
        if network == "BTC":
            return _btc_address(priv)
        if network == "TRON":
            return _tron_address(priv)
        if network == "ETH":
            return _eth_address(priv)
        raise ValueError(f"unsupported hot network: {network}")

    def user_privkey(self, network: str, index: int) -> int:
        """Private key of a user deposit address (account 0)."""
        return derive_priv(self._seed, _USER_PATHS[network] + [index])

    def main_privkey(self, network: str) -> int:
        """Private key of the main consolidation wallet on a chain."""
        return derive_priv(self._seed, _MAIN_PATHS[network])

    def main_address(self, coin: str, network: str) -> str:
        """The main wallet address sweeps consolidate user funds into."""
        priv = self.main_privkey(network)
        if network == "BTC":
            return _btc_address(priv)
        if network == "TRON":
            return _tron_address(priv)
        if network == "ETH":
            return _eth_address(priv)
        raise ValueError(f"unsupported main network: {network}")


_wallet: HdWallet | None = None
_wallet_invalid_logged = False


def get_wallet() -> HdWallet | None:
    """The configured wallet, or None when on-chain deposits are off.

    Disabled (None) when HD_WALLET_SEED is unset; an invalid phrase
    disables deposits too (logged once) instead of crashing the bot.
    """
    global _wallet, _wallet_invalid_logged
    if _wallet is not None:
        return _wallet
    if not HD_WALLET_SEED:
        return None
    try:
        _wallet = HdWallet(HD_WALLET_SEED)
    except ValueError:
        if not _wallet_invalid_logged:
            logger.error(
                "HD_WALLET_SEED is not a valid mnemonic phrase; "
                "on-chain deposits disabled"
            )
            _wallet_invalid_logged = True
        return None
    return _wallet


def deposits_enabled() -> bool:
    """True when on-chain deposits are active (seed configured)."""
    return get_wallet() is not None


WALLET_NOT_CONFIGURED = "not_configured"
WALLET_INVALID = "invalid"
WALLET_CONFIGURED = "configured"


def wallet_status() -> str:
    """Why the wallet is unavailable, for admin diagnostics.

    ``configured`` when a wallet is loaded, ``invalid`` when a phrase
    is set but cannot be used, ``not_configured`` when
    ``HD_WALLET_SEED`` is empty.
    """
    if get_wallet() is not None:
        return WALLET_CONFIGURED
    return WALLET_INVALID if HD_WALLET_SEED else WALLET_NOT_CONFIGURED


def enabled_deposit_networks(coin: str) -> tuple:
    """Networks (chains) a coin can be deposited on; () = manual only."""
    if get_wallet() is None:
        return ()
    return deposit_networks(coin)
