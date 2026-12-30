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

import base64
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
    if network in ("ETH", "BSC"):
        # BSC shares the Ethereum address format (0x + 20 bytes).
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


# -- TON (GRAM) Wallet V4R2 transfers ---------------------------------------
# Minimal cell/BOC builder for native GRAM transfers from the hot wallet
# (Wallet V4R2). The layout mirrors tonsdk's WalletV4ContractR2: signing
# cell = wallet_id(32) || valid_until(32) || seqno(32) || 0(8) || mode(8)
# with the internal-message ("order") cell as its only ref; the external
# message body inlines signature(512) || signing bits. Cell hashes use
# the representation hash with ref depths (see wallet_hd._ton_cell_hash).

TON_WALLET_ID = 698983191  # 0x29a9a317, mainnet workchain 0

# Canonical wallet-v4R2 code cell (BOC), needed only to deploy a fresh
# hot wallet inside its first outgoing transfer (seqno == 0).
_TON_V4R2_CODE_BOC_HEX = "B5EE9C72410214010002D4000114FF00F4A413F4BCF2C80B010201200203020148040504F8F28308D71820D31FD31FD31F02F823BBF264ED44D0D31FD31FD3FFF404D15143BAF2A15151BAF2A205F901541064F910F2A3F80024A4C8CB1F5240CB1F5230CBFF5210F400C9ED54F80F01D30721C0009F6C519320D74A96D307D402FB00E830E021C001E30021C002E30001C0039130E30D03A4C8CB1F12CB1FCBFF1011121302E6D001D0D3032171B0925F04E022D749C120925F04E002D31F218210706C7567BD22821064737472BDB0925F05E003FA403020FA4401C8CA07CBFFC9D0ED44D0810140D721F404305C810108F40A6FA131B3925F07E005D33FC8258210706C7567BA923830E30D03821064737472BA925F06E30D06070201200809007801FA00F40430F8276F2230500AA121BEF2E0508210706C7567831EB17080185004CB0526CF1658FA0219F400CB6917CB1F5260CB3F20C98040FB0006008A5004810108F45930ED44D0810140D720C801CF16F400C9ED540172B08E23821064737472831EB17080185005CB055003CF1623FA0213CB6ACB1FCB3FC98040FB00925F03E20201200A0B0059BD242B6F6A2684080A06B90FA0218470D4080847A4937D29910CE6903E9FF9837812801B7810148987159F31840201580C0D0011B8C97ED44D0D70B1F8003DB29DFB513420405035C87D010C00B23281F2FFF274006040423D029BE84C600201200E0F0019ADCE76A26840206B90EB85FFC00019AF1DF6A26840106B90EB858FC0006ED207FA00D4D422F90005C8CA0715CBFFC9D077748018C8CB05CB0222CF165005FA0214CB6B12CCCCC973FB00C84014810108F451F2A7020070810108D718FA00D33FC8542047810108F451F2A782106E6F746570748018C8CB05CB025006CF165004FA0214CB6A12CB1FCB3FC973FB0002006C810108D718FA00D33F305224810108F459F2A782106473747270748018C8CB05CB025005CF165003FA0213CB6ACB1F12CB3FC973FB00000AF400C9ED54696225E5"


class _TonCell:
    """Ordinary TON cell under construction: a bit list plus refs."""

    __slots__ = ("bits", "refs")

    def __init__(self):
        self.bits = []
        self.refs = []

    def write_uint(self, value, width):
        for shift in range(width - 1, -1, -1):
            self.bits.append((value >> shift) & 1)
        return self

    def write_bit(self, bit):
        self.bits.append(1 if bit else 0)
        return self

    def write_bytes(self, data):
        for byte in data:
            self.write_uint(byte, 8)
        return self

    def write_coins(self, amount_nano):
        """Varuint257: 4-bit byte length + big-endian value."""
        if amount_nano == 0:
            return self.write_uint(0, 4)
        size = (amount_nano.bit_length() + 7) // 8
        self.write_uint(size, 4)
        return self.write_uint(amount_nano, size * 8)

    def write_address(self, address):
        """addr_none for None, else addr_std ('10' + anycast + wc + hash)."""
        if address is None:
            return self.write_uint(0, 2)
        workchain, account_id = wallet_hd.ton_address_to_raw(address)
        self.write_uint(2, 2)
        self.write_bit(0)
        self.write_uint(workchain & 0xFF, 8)
        return self.write_bytes(account_id)

    def write_cell(self, other):
        self.bits.extend(other.bits)
        self.refs.extend(other.refs)
        return self

    @property
    def free_bits(self):
        return 1023 - len(self.bits)


def _ton_padded_bytes(bits):
    out = bytearray()
    for start in range(0, len(bits), 8):
        chunk = bits[start : start + 8]
        byte = 0
        for bit in chunk:
            byte = (byte << 1) | bit
        byte <<= 8 - len(chunk)
        if len(chunk) < 8:
            byte |= 1 << (7 - len(chunk))  # augment '1' bit
        out.append(byte)
    return bytes(out)


def _ton_depth_hash(cell, memo=None):
    """(depth, representation hash) exactly as wallet_hd._ton_cell_hash."""
    if memo is None:
        memo = {}
    key = id(cell)
    if key in memo:
        return memo[key]
    children = [_ton_depth_hash(ref, memo) for ref in cell.refs]
    bits_len = len(cell.bits)
    d2 = 2 * (bits_len // 8) + (1 if bits_len % 8 else 0)
    rep = bytes([len(cell.refs), d2]) + _ton_padded_bytes(cell.bits)
    for depth, _hash in children:
        rep += depth.to_bytes(2, "big")
    for _depth, child_hash in children:
        rep += child_hash
    depth = 0 if not children else 1 + max(d for d, _ in children)
    result = (depth, hashlib.sha256(rep).digest())
    memo[key] = result
    return result


def _ton_serialize_boc(root):
    cells = []
    seen = set()

    def visit(cell):
        if id(cell) in seen:
            return
        seen.add(id(cell))
        cells.append(cell)
        for ref in cell.refs:
            visit(ref)

    visit(root)
    index = {id(cell): i for i, cell in enumerate(cells)}
    body = bytearray()
    for cell in cells:
        bits_len = len(cell.bits)
        body.append(len(cell.refs))
        body.append(2 * (bits_len // 8) + (1 if bits_len % 8 else 0))
        body += _ton_padded_bytes(cell.bits)
        for ref in cell.refs:
            body.append(index[id(ref)])
    if len(cells) > 255 or len(body) > 0xFFFF:
        raise ValueError("BOC too large for 1-byte cell indices")
    offset_bytes = 1 if len(body) < 256 else 2
    out = bytearray(b"\xb5\xee\x9c\x72")
    out.append(0x01)  # size_bytes=1, no index table, no CRC
    out.append(offset_bytes)
    out.append(len(cells))
    out.append(1)  # roots
    out.append(0)  # absent
    out += len(body).to_bytes(offset_bytes, "big")
    out.append(0)  # root cell index
    return bytes(out + body)


def _ton_parse_boc(data):
    """Parse a BOC back into _TonCell roots (header layout as in tonsdk's
    parse_boc_header). Only ordinary cells are supported."""
    if data[:4] != b"\xb5\xee\x9c\x72":
        raise ValueError("bad BOC magic")
    flags = data[4]
    size_bytes = flags & 0x07
    has_idx = flags & 0x80
    pos = 5

    def read_int(width):
        nonlocal pos
        value = int.from_bytes(data[pos : pos + width], "big")
        pos += width
        return value

    offset_bytes = data[pos]
    pos += 1
    cells_count = read_int(size_bytes)
    roots_count = read_int(size_bytes)
    read_int(size_bytes)  # absent count
    tot_size = read_int(offset_bytes)
    root_indices = [read_int(size_bytes) for _ in range(roots_count)]
    if has_idx:
        pos += cells_count * offset_bytes
    end = pos + tot_size
    pairs = []
    while pos < end:
        d1, d2 = data[pos], data[pos + 1]
        pos += 2
        if d1 & 0x08:
            raise ValueError("exotic cells are not supported")
        ref_count = d1 % 8
        data_len = (d2 + 1) // 2
        chunk = data[pos : pos + data_len]
        pos += data_len
        if d2 % 2 == 0:
            n_bits = data_len * 8
        else:
            last = chunk[-1]
            if last == 0:
                raise ValueError("bad BOC padding")
            trailing_zeros = (last & -last).bit_length() - 1
            n_bits = (data_len - 1) * 8 + (8 - trailing_zeros - 1)
        cell = _TonCell()
        for i in range(n_bits):
            cell.bits.append((chunk[i >> 3] >> (7 - (i & 7))) & 1)
        ref_indices = [read_int(size_bytes) for _ in range(ref_count)]
        pairs.append((cell, ref_indices))
    objs = [cell for cell, _ in pairs]
    for cell, ref_indices in pairs:
        cell.refs = [objs[i] for i in ref_indices]
    return [objs[i] for i in root_indices]


_ED25519_L = 2**252 + 27742317777372353535851937790883648493


def _ed25519_sign(seed32: bytes, message: bytes) -> bytes:
    """RFC 8032 Ed25519 signature under a 32-byte seed (deterministic;
    same clamping/encoding as wallet_hd.ed25519_pubkey)."""
    digest = hashlib.sha512(seed32).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    prefix = digest[32:]
    pubkey = wallet_hd.ed25519_pubkey(seed32)
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % _ED25519_L
    rx, ry = wallet_hd._ed_point_mul(wallet_hd._ED25519_B, r)
    r_encoded = bytearray(ry.to_bytes(32, "little"))
    if rx & 1:
        r_encoded[31] |= 0x80
    k = (
        int.from_bytes(
            hashlib.sha512(bytes(r_encoded) + pubkey + message).digest(), "little"
        )
        % _ED25519_L
    )
    s = (r + k * scalar) % _ED25519_L
    return bytes(r_encoded) + s.to_bytes(32, "little")


def _ton_common_msg_info(header, state_init, body):
    """Header + optional state_init/body, inlining cells that fit
    (same fit rule as tonsdk's Contract.create_common_msg_info)."""
    cell = _TonCell()
    cell.write_cell(header)
    if state_init is not None:
        cell.write_bit(1)
        if cell.free_bits - 1 >= len(state_init.bits):
            cell.write_bit(0)
            cell.write_cell(state_init)
        else:
            cell.write_bit(1)
            cell.refs.append(state_init)
    else:
        cell.write_bit(0)
    if body is not None:
        if cell.free_bits >= len(body.bits):
            cell.write_bit(0)
            cell.write_cell(body)
        else:
            cell.write_bit(1)
            cell.refs.append(body)
    else:
        cell.write_bit(0)
    return cell


def _ton_is_bounceable(address: str) -> bool:
    if ":" in address:
        return False
    try:
        decoded = base64.urlsafe_b64decode(address + "=" * (-len(address) % 4))
    except Exception:
        return False
    return len(decoded) >= 1 and decoded[0] in (0x11, 0x91)


def build_ton_wallet_transfer(
    priv_seed, from_address, to_address, amount_nano, seqno, valid_until, send_mode=3
):
    """Signed BOC + external-message hash for a Wallet V4R2 native GRAM
    transfer with no payload (mirrors tonsdk's
    WalletV4ContractR2.create_transfer_message). seqno == 0 deploys
    the wallet via state_init and signs with valid_until = all-ones."""
    header = _TonCell()
    header.write_bit(0)  # int_msg_info
    header.write_bit(1)  # ihr_disabled
    header.write_bit(_ton_is_bounceable(to_address))
    header.write_bit(0)  # bounced
    header.write_address(None)  # src addr_none
    header.write_address(to_address)
    header.write_coins(amount_nano)
    header.write_bit(0)  # no currency collection
    header.write_coins(0)  # ihr fee
    header.write_coins(0)  # fwd fee
    header.write_uint(0, 64)  # created_lt
    header.write_uint(0, 32)  # created_at
    order = _ton_common_msg_info(header, None, None)

    signing = _TonCell()
    signing.write_uint(TON_WALLET_ID, 32)
    signing.write_uint(0xFFFFFFFF if seqno == 0 else valid_until, 32)
    signing.write_uint(seqno, 32)
    signing.write_uint(0, 8)  # v4 signing prefix byte (tonsdk parity)
    signing.write_uint(send_mode, 8)
    signing.refs.append(order)

    _depth, signing_hash = _ton_depth_hash(signing)
    signature = _ed25519_sign(priv_seed, signing_hash)

    body = _TonCell()
    body.write_bytes(signature)
    body.write_cell(signing)

    state_init = None
    if seqno == 0:
        data_cell = _TonCell()
        data_cell.write_uint(0, 32)  # seqno
        data_cell.write_uint(TON_WALLET_ID, 32)
        data_cell.write_bytes(wallet_hd.ed25519_pubkey(priv_seed))
        data_cell.write_bit(0)  # no plugins
        code_cell = _ton_parse_boc(bytes.fromhex(_TON_V4R2_CODE_BOC_HEX))[0]
        state_init = _TonCell()
        for bit in (0, 0, 1, 1, 0):  # code + data present, nothing else
            state_init.write_bit(bit)
        state_init.refs = [code_cell, data_cell]

    ext_header = _TonCell()
    ext_header.write_uint(2, 2)  # ext_msg_info
    ext_header.write_address(None)  # src addr_none
    ext_header.write_address(from_address)
    ext_header.write_coins(0)  # import fee
    external = _ton_common_msg_info(ext_header, state_init, body)

    _depth, msg_hash = _ton_depth_hash(external)
    return _ton_serialize_boc(external), msg_hash.hex()
