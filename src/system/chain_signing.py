"""Transaction building/signing for hot-wallet withdrawals.

Pure functions over plain data (no I/O): the withdrawal worker
fetches UTXOs/balances/nonces, calls these builders, and broadcasts
the results. Signing uses :func:`src.system.wallet_hd.sign_digest`.

Supported builders:
- BTC: coin selection + BIP143 segwit sighash + serialization.
- ETH/ERC-20: legacy EIP-155 transaction (RLP encoded).
- Tron: signature over sha256(raw_data) for triggerSmartContract
  transactions built by TronGrid.

Address validators cover the destination formats users paste in:
BTC bech32 (bc1q/bc1p) and Base58Check (1.../3...), Litecoin
bech32 (ltc1q/ltc1p) and Base58Check (L.../M...), Tron T...,
Ethereum 0x..., TON/GRAM user-friendly (UQ.../EQ...) and raw form.
"""

import hashlib
import struct

from Crypto.Hash import keccak

from src.system import wallet_hd


class InsufficientFunds(Exception):
    """Hot wallet cannot cover amount + network fee right now."""


# -- hex/base58 helpers ----------------------------------------------------

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _base58check_decode(address: str) -> bytes | None:
    """Decode a Base58Check string to payload (checksum verified)."""
    num = 0
    for ch in address:
        idx = _B58_ALPHABET.find(ch)
        if idx < 0:
            return None
        num = num * 58 + idx
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    raw = b"\x00" * (len(address) - len(address.lstrip("1"))) + raw
    if len(raw) < 5:
        return None
    payload, checksum = raw[:-4], raw[-4:]
    expect = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    return payload if checksum == expect else None


# -- address validation / scripts ------------------------------------------


def _bech32_decode(addr: str):
    """Return (hrp, witness_version, program_bytes) or None if invalid."""
    if len(addr) < 8 or len(addr) > 90:
        return None
    lower, upper = addr.lower(), addr.upper()
    if addr != lower and addr != upper:
        return None
    addr = lower
    pos = addr.rfind("1")
    if pos < 1 or pos + 7 > len(addr):
        return None
    hrp = addr[:pos]
    charset = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
    try:
        data = [charset.index(c) for c in addr[pos + 1 :]]
    except ValueError:
        return None
    if (
        wallet_hd._bech32_polymod(
            [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp] + data
        )
        != 1
    ):
        return None
    values = data[:-6]
    if not values:
        return None
    version = values[0]
    if version > 16:
        return None
    program = _convertbits(values[1:], 5, 8, pad=False)
    if program is None:
        return None
    if version == 0 and len(program) not in (20, 32):
        return None
    if version == 1 and len(program) != 32:
        return None
    if not (2 <= len(program) <= 40):
        return None
    return hrp, version, bytes(program)


def _convertbits(data, frombits, tobits, pad=True):
    acc = 0
    bits = 0
    out = []
    maxv = (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if pad:
        if bits:
            out.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        return None
    return out


def _is_zero_hash(data: bytes) -> bool:
    return not any(data)


def validate_btc_address(address: str) -> bool:
    if not isinstance(address, str) or not address:
        return False
    decoded = _bech32_decode(address)
    if decoded is not None:
        hrp, _version, program = decoded
        return hrp in ("bc", "tb") and not _is_zero_hash(program)
    payload = _base58check_decode(address)
    return (
        payload is not None
        and len(payload) == 21
        and payload[0] in (0x00, 0x05)
        and not _is_zero_hash(payload[1:])
    )


def validate_tron_address(address: str) -> bool:
    if not isinstance(address, str):
        return False
    payload = _base58check_decode(address)
    return (
        payload is not None
        and len(payload) == 21
        and payload[0] == 0x41
        and not _is_zero_hash(payload[1:])
    )


def validate_ltc_address(address: str) -> bool:
    if not isinstance(address, str) or not address:
        return False
    decoded = _bech32_decode(address)
    if decoded is not None:
        hrp, _version, program = decoded
        return hrp in ("ltc", "ltbc") and not _is_zero_hash(program)
    payload = _base58check_decode(address)
    # 0x30 = Litecoin P2PKH (L...), 0x32 = P2SH (M...)
    return (
        payload is not None
        and len(payload) == 21
        and payload[0] in (0x30, 0x32)
        and not _is_zero_hash(payload[1:])
    )


def validate_ton_address(address: str) -> bool:
    """Mainnet workchain-0 TON address: UQ.../EQ... or raw 0:<hex>."""
    parsed = wallet_hd.ton_address_to_raw(address)
    return parsed is not None and parsed[0] == 0 and not _is_zero_hash(parsed[1])


def validate_eth_address(address: str) -> bool:
    if not isinstance(address, str) or len(address) != 42:
        return False
    if not address.startswith("0x"):
        return False
    try:
        value = int(address[2:], 16)
    except ValueError:
        return False
    return value != 0


def validate_address(network: str, address: str) -> bool:
    if network == "BTC":
        return validate_btc_address(address)
    if network == "LTC":
        return validate_ltc_address(address)
    if network == "TRON":
        return validate_tron_address(address)
    if network == "ETH":
        return validate_eth_address(address)
    if network == "TON":
        return validate_ton_address(address)
    return False


# Base58Check version bytes per UTXO network: (P2PKH, P2SH).
_UTXO_VERSIONS = {
    "BTC": (0x00, 0x05),
    "LTC": (0x30, 0x32),
}


def btc_address_to_scriptpubkey(address: str, network: str = "BTC") -> bytes:
    """scriptPubKey for a validated BTC/LTC destination address."""
    decoded = _bech32_decode(address)
    if decoded is not None:
        _hrp, version, program = decoded
        op_code = 0x00 if version == 0 else 0x50 + version  # OP_0 .. OP_16
        return bytes([op_code, len(program)]) + program
    payload = _base58check_decode(address)
    if payload is None or len(payload) != 21:
        raise ValueError(f"invalid {network} address: {address}")
    p2pkh_version, p2sh_version = _UTXO_VERSIONS.get(network, (0x00, 0x05))
    if payload[0] == p2pkh_version:  # P2PKH
        return b"\x76\xa9\x14" + payload[1:] + b"\x88\xac"
    if payload[0] == p2sh_version:  # P2SH
        return b"\xa9\x14" + payload[1:] + b"\x87"
    raise ValueError(f"unsupported {network} address version: {address}")


# -- BTC transaction building (BIP143 segwit) --------------------------------

_DUST_LIMIT = 546


def _varint(n: int) -> bytes:
    if n < 253:
        return bytes([n])
    if n <= 0xFFFF:
        return b"\xfd" + struct.pack("<H", n)
    return b"\xfe" + struct.pack("<I", n)


def _der_sig(r: int, s: int) -> bytes:
    def enc(x):
        b = x.to_bytes((x.bit_length() + 7) // 8 or 1, "big")
        return b"\x00" + b if b[0] & 0x80 else b

    rb, sb = enc(r), enc(s)
    return (
        b"\x30"
        + bytes([len(rb) + len(sb) + 4])
        + b"\x02"
        + bytes([len(rb)])
        + rb
        + b"\x02"
        + bytes([len(sb)])
        + sb
    )


def _btc_vbytes(n_inputs: int, n_outputs: int) -> int:
    # Conservative segwit P2WPKH estimate: overhead + inputs + outputs.
    return 11 + 68 * n_inputs + 31 * n_outputs


def build_btc_tx(
    priv: int,
    utxos: list,
    dest_address: str,
    amount_sat,
    fee_rate_sat_vb: int,
    spend_all: bool = False,
    dest_network: str = "BTC",
):
    """Build+sign a segwit send tx. Change returns to the hot address.

    utxos: [{"txid": hex display order, "vout": int, "value": sat}]
    from the hot address. Returns dict with raw hex, txid, fee_sat,
    inputs used, and (digest, r, s) per signature for testing.
    Raises InsufficientFunds when UTXOs cannot cover amount+fee.
    """
    pubkey = wallet_hd.secp256k1_pubkey(priv, compressed=True)
    script_code = b"\x76\xa9\x14" + wallet_hd._hash160(pubkey) + b"\x88\xac"
    dest_script = btc_address_to_scriptpubkey(dest_address, dest_network)
    change_script = b"\x00\x14" + wallet_hd._hash160(pubkey)

    ordered = sorted(utxos, key=lambda u: u["value"], reverse=True)
    if spend_all:
        # Sweep: spend every UTXO into one output; the amount is what
        # remains after the fee (amount_sat is ignored).
        selected = ordered
        total = sum(u["value"] for u in selected)
        fee_sat = _btc_vbytes(len(selected), 1) * fee_rate_sat_vb
        amount_sat = total - fee_sat
        if amount_sat <= 0:
            raise InsufficientFunds(
                f"{dest_network} sweep: fee {fee_sat} >= total {total}"
            )
        outputs = [(amount_sat, dest_script)]
    else:
        selected = []
        total = 0
        for utxo in ordered:
            selected.append(utxo)
            total += utxo["value"]
            fee = _btc_vbytes(len(selected), 2) * fee_rate_sat_vb
            if total >= amount_sat + fee:
                break
        else:
            raise InsufficientFunds(
                f"BTC hot UTXOs {total} < amount {amount_sat} + fee"
            )

        fee_sat = _btc_vbytes(len(selected), 2) * fee_rate_sat_vb
        change_sat = total - amount_sat - fee_sat
        outputs = [(amount_sat, dest_script)]
        if change_sat >= _DUST_LIMIT:
            outputs.append((change_sat, change_script))
        else:
            fee_sat = total - amount_sat  # dust folds into the fee

    sequence = 0xFFFFFFFF
    hash_prevouts = hashlib.sha256(
        hashlib.sha256(
            b"".join(
                bytes.fromhex(u["txid"])[::-1] + struct.pack("<I", u["vout"])
                for u in selected
            )
        ).digest()
    ).digest()
    hash_sequence = hashlib.sha256(
        hashlib.sha256(struct.pack("<I", sequence) * len(selected)).digest()
    ).digest()
    hash_outputs = hashlib.sha256(
        hashlib.sha256(
            b"".join(
                struct.pack("<Q", value) + _varint(len(script)) + script
                for value, script in outputs
            )
        ).digest()
    ).digest()

    signatures = []
    witnesses = []
    for i, utxo in enumerate(selected):
        preimage = (
            struct.pack("<I", 2)
            + hash_prevouts
            + hash_sequence
            + bytes.fromhex(utxo["txid"])[::-1]
            + struct.pack("<I", utxo["vout"])
            + _varint(len(script_code))
            + script_code
            + struct.pack("<Q", utxo["value"])
            + struct.pack("<I", sequence)
            + hash_outputs
            + struct.pack("<I", 0)
            + struct.pack("<I", 1)
        )
        digest = hashlib.sha256(hashlib.sha256(preimage).digest()).digest()
        r, s, _recid = wallet_hd.sign_digest(priv, digest)
        sig = _der_sig(r, s) + b"\x01"
        signatures.append((digest, r, s))
        witnesses.append((sig, pubkey))

    def serialize(with_witness: bool) -> bytes:
        raw = struct.pack("<I", 2)
        if with_witness:
            raw += b"\x00\x01"
        raw += _varint(len(selected))
        for utxo in selected:
            raw += bytes.fromhex(utxo["txid"])[::-1]
            raw += struct.pack("<I", utxo["vout"])
            raw += b"\x00"  # empty scriptSig
            raw += struct.pack("<I", sequence)
        raw += _varint(len(outputs))
        for value, script in outputs:
            raw += struct.pack("<Q", value) + _varint(len(script)) + script
        if with_witness:
            for sig, pk in witnesses:
                raw += _varint(2)
                raw += _varint(len(sig)) + sig
                raw += _varint(len(pk)) + pk
        raw += struct.pack("<I", 0)
        return raw

    raw_full = serialize(with_witness=True)
    txid = (
        hashlib.sha256(hashlib.sha256(serialize(with_witness=False)).digest())
        .digest()[::-1]
        .hex()
    )
    return {
        "raw_hex": raw_full.hex(),
        "txid": txid,
        "fee_sat": fee_sat,
        "inputs": selected,
        "signatures": signatures,
    }


# -- Ethereum (EIP-155 legacy) -----------------------------------------------


def rlp_encode(item) -> bytes:
    """RLP-encode ints (minimal big-endian), bytes, and nested lists."""
    if isinstance(item, list):
        payload = b"".join(rlp_encode(x) for x in item)
        return _rlp_prefix(len(payload), 0xC0) + payload
    if isinstance(item, int):
        if item == 0:
            return b"\x80"
        data = item.to_bytes((item.bit_length() + 7) // 8, "big")
        if len(data) == 1 and data[0] < 0x80:
            return data
        return _rlp_prefix(len(data), 0x80) + data
    data = bytes(item)
    if len(data) == 1 and data[0] < 0x80:
        return data
    return _rlp_prefix(len(data), 0x80) + data


def _rlp_prefix(length: int, offset: int) -> bytes:
    if length <= 55:
        return bytes([offset + length])
    len_bytes = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([offset + 55 + len(len_bytes)]) + len_bytes


def build_eth_tx(
    priv: int,
    nonce: int,
    gas_price: int,
    gas_limit: int,
    to_address: str,
    value_wei: int,
    data: bytes = b"",
    chain_id: int = 1,
):
    """Build+sign an EIP-155 legacy tx; returns (raw_bytes, txid_hex)."""
    to_bytes = bytes.fromhex(to_address.removeprefix("0x"))
    unsigned = [nonce, gas_price, gas_limit, to_bytes, value_wei, data]
    sighash = (
        keccak.new(digest_bits=256)
        .update(rlp_encode(unsigned + [chain_id, 0, 0]))
        .digest()
    )
    r, s, recid = wallet_hd.sign_digest(priv, sighash)
    v = chain_id * 2 + 35 + recid
    raw = rlp_encode(unsigned + [v, r, s])
    txid = "0x" + keccak.new(digest_bits=256).update(raw).digest().hex()
    return raw, txid


def eth_transfer_data(dest_address: str, amount_raw: int) -> bytes:
    """ERC-20 transfer(address,uint256) calldata."""
    addr = dest_address.removeprefix("0x").lower().rjust(64, "0")
    return bytes.fromhex("a9059cbb" + addr + f"{amount_raw:064x}")


# -- Tron ----------------------------------------------------------------------


def tron_sign(priv: int, raw_data_hex: str) -> str:
    """Tron signature (65 bytes hex, v = 27 + recovery id) over sha256."""
    digest = hashlib.sha256(bytes.fromhex(raw_data_hex)).digest()
    r, s, recid = wallet_hd.sign_digest(priv, digest)
    sig = r.to_bytes(32, "big") + s.to_bytes(32, "big") + bytes([27 + recid])
    return sig.hex()


def tron_hex_address(address: str) -> str:
    """Base58Check T-address -> hex form (41-prefixed, lowercase)."""
    payload = _base58check_decode(address)
    if payload is None:
        raise ValueError(f"invalid Tron address: {address}")
    return payload.hex()
