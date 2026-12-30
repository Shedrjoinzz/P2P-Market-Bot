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
  LTC:  m/84'/2'/0'/0/index        (native segwit)
  TRON: m/44'/195'/0'/0/index
  GRAM: m/44'/607'/0'/0'/index'    (TON SLIP-0010, all hardened)

GRAM (ex-Toncoin) lives on the TON blockchain: its "address" is a
Wallet V4R2 smart-contract account id derived from an Ed25519 key
(SLIP-0010), not a secp256k1 key. All TON path levels are hardened.

Correctness is pinned by tests against independently generated
vectors (bip-utils 2.14.1 outputs for the canonical test mnemonic).
"""

import base64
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


def _segwit_address(priv: int, hrp: str) -> str:
    """BIP84 native-segwit P2WPKH address for a bech32 HRP."""
    payload = _hash160(_ser_p(priv))
    witprog = _bech32_convertbits(payload, 8, 5)
    return _bech32_encode(hrp, [0] + witprog)


def _btc_address(priv: int) -> str:
    """BIP84 native-segwit P2WPKH address (bc1q...)."""
    return _segwit_address(priv, "bc")


def _ltc_address(priv: int) -> str:
    """BIP84 native-segwit P2WPKH Litecoin address (ltc1q...)."""
    return _segwit_address(priv, "ltc")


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


# -- TON (GRAM): SLIP-0010 Ed25519 + Wallet V4R2 address ---------------


_ED25519_Q = 2**255 - 19
_ED25519_D = (-121665 * pow(121666, -1, _ED25519_Q)) % _ED25519_Q
_ED25519_I = pow(2, (_ED25519_Q - 1) // 4, _ED25519_Q)


def _ed25519_recover_x(y: int) -> int:
    xx = (y * y - 1) * pow(_ED25519_D * y * y + 1, -1, _ED25519_Q) % _ED25519_Q
    x = pow(xx, (_ED25519_Q + 3) // 8, _ED25519_Q)
    if (x * x - xx) % _ED25519_Q != 0:
        x = x * _ED25519_I % _ED25519_Q
    if x & 1:
        x = _ED25519_Q - x
    return x


_ED25519_BY = 4 * pow(5, -1, _ED25519_Q) % _ED25519_Q
_ED25519_B = (_ed25519_recover_x(_ED25519_BY), _ED25519_BY)


def _ed_point_add(p1, p2):
    x1, y1 = p1
    x2, y2 = p2
    t = _ED25519_D * x1 * x2 * y1 * y2 % _ED25519_Q
    x3 = (x1 * y2 + x2 * y1) * pow(1 + t, -1, _ED25519_Q) % _ED25519_Q
    y3 = (y1 * y2 + x1 * x2) * pow(1 - t, -1, _ED25519_Q) % _ED25519_Q
    return x3, y3


def _ed_point_mul(point, scalar: int):
    result = (0, 1)
    addend = point
    while scalar:
        if scalar & 1:
            result = _ed_point_add(result, addend)
        addend = _ed_point_add(addend, addend)
        scalar >>= 1
    return result


def ed25519_pubkey(seed32: bytes) -> bytes:
    """RFC 8032 Ed25519 public key for a 32-byte private seed."""
    digest = hashlib.sha512(seed32).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    x, y = _ed_point_mul(_ED25519_B, scalar)
    encoded = bytearray(y.to_bytes(32, "little"))
    if x & 1:
        encoded[31] |= 0x80
    return bytes(encoded)


_SLIP10_ED25519_KEY = b"ed25519 seed"


def _slip10_master(seed: bytes):
    digest = hmac.new(_SLIP10_ED25519_KEY, seed, hashlib.sha512).digest()
    return digest[:32], digest[32:]


def _slip10_ckd_priv(priv: bytes, chain: bytes, index: int):
    if index < _HARDENED:
        raise ValueError("SLIP-0010 Ed25519 derivation is hardened-only")
    data = b"\x00" + priv + index.to_bytes(4, "big")
    digest = hmac.new(chain, data, hashlib.sha512).digest()
    return digest[:32], digest[32:]


def derive_ton_privkey(seed: bytes, path) -> bytes:
    """SLIP-0010 Ed25519 private seed (32 bytes) for a hardened path."""
    priv, chain = _slip10_master(seed)
    for index in path:
        priv, chain = _slip10_ckd_priv(priv, chain, index)
    return priv


def ton_privkey_from_seed(seed: bytes, account: int, index: int = 0) -> bytes:
    """TON key at m/44'/607'/account'/0'/index' (every level hardened)."""
    path = [
        44 | _HARDENED,
        607 | _HARDENED,
        account | _HARDENED,
        0 | _HARDENED,
        index | _HARDENED,
    ]
    return derive_ton_privkey(seed, path)


# Wallet V4R2 contract code cell (representation hash + depth are the
# well-known published constants; pinned by tests against the official
# @ton/ton derivation vectors).
_TON_V4R2_CODE_HASH = bytes.fromhex(
    "feb5ff6820e2ff0d9483e7e0d62c817d846789fb4ae580c878866d959dabd5c0"
)
_TON_V4R2_CODE_DEPTH = 7
_TON_WALLET_ID = 698983191  # 0x29a9a317, mainnet workchain 0


def _crc16_xmodem(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def _ton_cell_hash(padded_data: bytes, bits_len: int, refs) -> bytes:
    """Representation hash of an ordinary cell.

    ``refs`` are (depth, hash) pairs; the serialization is
    d1 || d2 || data || depths(2B each) || child hashes.
    """
    d1 = len(refs)
    d2 = 2 * (bits_len // 8) + (1 if bits_len % 8 else 0)
    rep = bytes([d1, d2]) + padded_data
    for depth, _hash in refs:
        rep += depth.to_bytes(2, "big")
    for _depth, child_hash in refs:
        rep += child_hash
    return hashlib.sha256(rep).digest()


def _ton_v4r2_account_id(pubkey: bytes) -> bytes:
    """Raw 32-byte account id of a Wallet V4R2 contract for `pubkey`."""
    # Data cell: seqno(32) 0 + wallet_id(32) + pubkey(256) + bit 0,
    # 321 bits total; the trailing partial byte is 0x40 (0 bit + pad 1).
    data_bits = (
        (0).to_bytes(4, "big") + _TON_WALLET_ID.to_bytes(4, "big") + pubkey + b"\x40"
    )
    data_hash = _ton_cell_hash(data_bits, 321, [])
    # StateInit cell bits 00110 (no split_depth, no special, code and
    # data present, empty library dict) padded to one byte 0x34.
    return _ton_cell_hash(
        b"\x34",
        5,
        [(_TON_V4R2_CODE_DEPTH, _TON_V4R2_CODE_HASH), (0, data_hash)],
    )


def ton_user_friendly_address(
    account_id: bytes,
    workchain: int = 0,
    bounceable: bool = False,
    testnet: bool = False,
) -> str:
    """TEP-2 user-friendly address (UQ... for mainnet non-bounceable)."""
    tag = 0x11
    if not bounceable:
        tag |= 0x40
    if testnet:
        tag |= 0x80
    payload = bytes([tag, workchain & 0xFF]) + account_id
    payload += _crc16_xmodem(payload).to_bytes(2, "big")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def ton_address_to_raw(address: str):
    """(workchain, account_id) for a TON address, or None if invalid.

    Accepts raw ``0:<64 hex>`` and user-friendly forms (bounceable or
    not, mainnet or testnet) with the CRC16 checksum verified.
    """
    if not isinstance(address, str) or not address:
        return None
    if ":" in address:
        wc_part, _, hash_part = address.partition(":")
        try:
            workchain = int(wc_part)
            account_id = bytes.fromhex(hash_part)
        except ValueError:
            return None
        return (workchain, account_id) if len(account_id) == 32 else None
    try:
        decoded = base64.urlsafe_b64decode(address + "=" * (-len(address) % 4))
    except Exception:
        return None
    if len(decoded) != 36:
        return None
    if decoded[0] not in (0x11, 0x51, 0x91, 0xD1):
        return None
    if _crc16_xmodem(decoded[:34]) != int.from_bytes(decoded[34:36], "big"):
        return None
    wc_byte = decoded[1]
    workchain = wc_byte - 256 if wc_byte >= 128 else wc_byte
    return workchain, decoded[2:34]


def _ton_address(priv_seed: bytes) -> str:
    """GRAM deposit address (non-bounceable UQ...) for a TON key."""
    account_id = _ton_v4r2_account_id(ed25519_pubkey(priv_seed))
    return ton_user_friendly_address(account_id, 0, bounceable=False)


def ton_deposit_address(seed: bytes, index: int, account: int = 0) -> str:
    """GRAM address at m/44'/607'/account'/0'/index'."""
    return _ton_address(ton_privkey_from_seed(seed, account, index))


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


def ltc_deposit_address(seed: bytes, index: int, account: int = 0) -> str:
    """P2WPKH Litecoin address at m/84'/2'/account'/0/index."""
    path = [
        84 | _HARDENED,
        2 | _HARDENED,
        account | _HARDENED,
        0,
        index,
    ]
    return _ltc_address(derive_priv(seed, path))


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
    "LTC": [84 | _HARDENED, 2 | _HARDENED, HOT_ACCOUNT | _HARDENED, 0, 0],
    "TRON": [44 | _HARDENED, 195 | _HARDENED, HOT_ACCOUNT | _HARDENED, 0, 0],
    "ETH": [44 | _HARDENED, 60 | _HARDENED, HOT_ACCOUNT | _HARDENED, 0, 0],
    # BSC reuses the Ethereum derivation: same keys/addresses,
    # different chain (balances live on BSC, not Ethereum).
    "BSC": [44 | _HARDENED, 60 | _HARDENED, HOT_ACCOUNT | _HARDENED, 0, 0],
}

_MAIN_PATHS = {
    "BTC": [84 | _HARDENED, 0 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
    "LTC": [84 | _HARDENED, 2 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
    "TRON": [44 | _HARDENED, 195 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
    "ETH": [44 | _HARDENED, 60 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
    "BSC": [44 | _HARDENED, 60 | _HARDENED, MAIN_ACCOUNT | _HARDENED, 0, 0],
}

# User-account (account 0) path templates; the last element is the index.
_USER_PATHS = {
    "BTC": [84 | _HARDENED, 0 | _HARDENED, 0 | _HARDENED, 0],
    "LTC": [84 | _HARDENED, 2 | _HARDENED, 0 | _HARDENED, 0],
    "TRON": [44 | _HARDENED, 195 | _HARDENED, 0 | _HARDENED, 0],
    "ETH": [44 | _HARDENED, 60 | _HARDENED, 0 | _HARDENED, 0],
    "BSC": [44 | _HARDENED, 60 | _HARDENED, 0 | _HARDENED, 0],
}


class HdWallet:
    """Derives per-user deposit addresses from the master mnemonic."""

    def __init__(self, mnemonic: str):
        self._seed = seed_from_mnemonic(mnemonic)

    def address(self, coin: str, network: str, index: int) -> str:
        """Address for a (coin, network) route at a chain allocation index."""
        if (coin, network) == ("BTC", "BTC"):
            return btc_deposit_address(self._seed, index)
        if (coin, network) == ("LTC", "LTC"):
            return ltc_deposit_address(self._seed, index)
        if (coin, network) == ("GRAM", "TON"):
            return ton_deposit_address(self._seed, index)
        if (coin, network) in (("USDT", "TRON"), ("TRX", "TRON")):
            return tron_deposit_address(self._seed, index)
        if network == "ETH" and coin in ("ETH", "USDT", "USDC", "XAUT"):
            return eth_deposit_address(self._seed, index)
        if (coin, network) == ("USDT", "BSC"):
            return eth_deposit_address(self._seed, index)
        raise ValueError(f"unsupported deposit route: {coin} on {network}")

    def ton_privkey(self, account: int, index: int = 0) -> bytes:
        """TON (GRAM) Ed25519 private seed for an account/index pair."""
        return ton_privkey_from_seed(self._seed, account, index)

    def ton_hot_privkey(self) -> bytes:
        """Private seed of the GRAM hot wallet (BIP44 account 1)."""
        return self.ton_privkey(HOT_ACCOUNT, 0)

    def ton_main_privkey(self) -> bytes:
        """Private seed of the GRAM main wallet (BIP44 account 2)."""
        return self.ton_privkey(MAIN_ACCOUNT, 0)

    def ton_user_privkey(self, index: int) -> bytes:
        """Private seed of a per-user GRAM deposit address (account 0)."""
        return self.ton_privkey(0, index)

    def hot_privkey(self, network: str) -> int:
        """Private key of the single hot wallet on a chain (for signing)."""
        return derive_priv(self._seed, _HOT_PATHS[network])

    def hot_address(self, coin: str, network: str) -> str:
        """The hot wallet address withdrawals are sent from."""
        if network == "TON":
            return _ton_address(self.ton_hot_privkey())
        priv = self.hot_privkey(network)
        if network == "BTC":
            return _btc_address(priv)
        if network == "LTC":
            return _ltc_address(priv)
        if network == "TRON":
            return _tron_address(priv)
        if network in ("ETH", "BSC"):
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
        if network == "TON":
            return _ton_address(self.ton_main_privkey())
        priv = self.main_privkey(network)
        if network == "BTC":
            return _btc_address(priv)
        if network == "LTC":
            return _ltc_address(priv)
        if network == "TRON":
            return _tron_address(priv)
        if network in ("ETH", "BSC"):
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
