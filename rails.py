"""OrbitSplit money rails: multi-chain deposit / withdrawal instructions,
Stellar anchor (SEP-24 / SEP-31) discovery, and QRIS payloads.

Honesty box — what is real here and what is not:

* Stellar deposit/withdrawal instructions are real SEP-7 URIs, and the
  anchor discovery below talks to the live Stellar test anchor
  (testanchor.stellar.org): its stellar.toml advertises SEP-6/12/24/31/38
  endpoints and its SEP-24 /info lists deposit/withdraw assets. Starting
  an interactive SEP-24 session needs a SEP-10 token signed by the
  *user's* wallet, so OrbitSplit prepares everything up to that signature
  and never asks for a secret key.
* Other chains (Ethereum, Base, Polygon, BNB Chain, Arbitrum, Solana,
  Bitcoin) get validated addresses (EIP-55 checksum, base58, bech32),
  standard payment URIs (EIP-681, Solana Pay, BIP-21) and QR payloads.
  OrbitSplit does not custody funds on any chain and does not operate a
  bridge: moving value between chains goes through an anchor/bridge the
  user chooses, and the UI says so.
* QRIS payloads are spec-shaped EMVCo merchant-presented codes with a
  valid CRC, generated locally for demo purposes. They are NOT registered
  with Bank Indonesia and will not settle in a banking app. Production
  QRIS requires a licensed acquirer (PJSP) merchant account; OrbitSplit
  only formats the payload such an account would issue.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from orbitsplit import (KNOWN_ASSETS, Store, fmt_amount,
                        is_valid_stellar_address, new_id, parse_amount,
                        sep7_pay_uri)

# --------------------------------------------------------------------------
# Chain registry
# --------------------------------------------------------------------------

# USDC contract addresses are the canonical Circle deployments (mainnet).
CHAINS = {
    "stellar": {
        "name": "Stellar", "symbol": "XLM", "family": "stellar",
        "network": "testnet (demo) / mainnet", "decimals": 7,
        "explorer": "https://stellar.expert/explorer/testnet",
        "usdc": None, "memo_required": True,
        "note": "Native rail. Deposits reconcile by memo on Horizon; "
                "fiat on/off-ramp via SEP-24 anchors.",
    },
    "ethereum": {
        "name": "Ethereum", "symbol": "ETH", "family": "evm",
        "chain_id": 1, "network": "mainnet", "decimals": 18,
        "explorer": "https://etherscan.io",
        "usdc": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
        "note": "Highest fees; prefer Base/Polygon for small amounts.",
    },
    "base": {
        "name": "Base", "symbol": "ETH", "family": "evm",
        "chain_id": 8453, "network": "mainnet", "decimals": 18,
        "explorer": "https://basescan.org",
        "usdc": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "note": "Cheap USDC rail; same address format as Ethereum — "
                "the network selection is what matters.",
    },
    "polygon": {
        "name": "Polygon", "symbol": "POL", "family": "evm",
        "chain_id": 137, "network": "mainnet", "decimals": 18,
        "explorer": "https://polygonscan.com",
        "usdc": "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
        "note": "Cheap and widely supported by exchanges.",
    },
    "bnb": {
        "name": "BNB Chain", "symbol": "BNB", "family": "evm",
        "chain_id": 56, "network": "mainnet", "decimals": 18,
        "explorer": "https://bscscan.com",
        "usdc": "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d",
        "note": "Check the token: bridged USDC variants also circulate.",
    },
    "arbitrum": {
        "name": "Arbitrum One", "symbol": "ETH", "family": "evm",
        "chain_id": 42161, "network": "mainnet", "decimals": 18,
        "explorer": "https://arbiscan.io",
        "usdc": "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",
        "note": "Native Circle USDC; avoid the bridged USDC.e.",
    },
    "solana": {
        "name": "Solana", "symbol": "SOL", "family": "solana",
        "network": "mainnet-beta", "decimals": 9,
        "explorer": "https://solscan.io",
        "usdc": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "note": "Solana Pay URI; reference key can tag the payment.",
    },
    "bitcoin": {
        "name": "Bitcoin", "symbol": "BTC", "family": "bitcoin",
        "network": "mainnet", "decimals": 8,
        "explorer": "https://mempool.space",
        "usdc": None,
        "note": "BIP-21 URI. Confirmations are slow; Lightning is the "
                "fast path (not wired up in this demo).",
    },
}

ASSETS_BY_CHAIN = {
    "stellar": ["XLM", "USDC", "EURC"],
    "ethereum": ["ETH", "USDC"], "base": ["ETH", "USDC"],
    "polygon": ["POL", "USDC"], "bnb": ["BNB", "USDC"],
    "arbitrum": ["ETH", "USDC"], "solana": ["SOL", "USDC"],
    "bitcoin": ["BTC"],
}


def chain_info(chain: str) -> dict:
    info = CHAINS.get((chain or "").strip().lower())
    if info is None:
        raise ValueError(f"unknown chain: {chain!r} "
                         f"(supported: {', '.join(CHAINS)})")
    return {"id": chain.strip().lower(), **info,
            "assets": ASSETS_BY_CHAIN[chain.strip().lower()]}


# --------------------------------------------------------------------------
# Keccak-256 (for EIP-55) — hashlib.sha3_256 is NIST SHA-3, not Keccak.
# --------------------------------------------------------------------------

_RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A,
       0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
       0x8000000080008081, 0x8000000000008009, 0x000000000000008A,
       0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
       0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
       0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
       0x000000000000800A, 0x800000008000000A, 0x8000000080008081,
       0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61],
        [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_MASK = (1 << 64) - 1


def _rol(x: int, n: int) -> int:
    return ((x << n) | (x >> (64 - n))) & _MASK if n else x


def keccak256(data: bytes) -> bytes:
    rate = 136  # 1088-bit rate for 256-bit output
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != rate - 1:
        padded.append(0)
    padded.append(0x80)
    state = [[0] * 5 for _ in range(5)]
    for off in range(0, len(padded), rate):
        block = padded[off:off + rate]
        for i in range(rate // 8):
            lane = int.from_bytes(block[i * 8:(i + 1) * 8], "little")
            state[i % 5][i // 5] ^= lane
        for rnd in range(24):
            c = [state[x][0] ^ state[x][1] ^ state[x][2] ^ state[x][3]
                 ^ state[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            for x in range(5):
                for y in range(5):
                    state[x][y] ^= d[x]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol(state[x][y],
                                                      _ROT[x][y])
            for x in range(5):
                for y in range(5):
                    state[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y])
                                              & b[(x + 2) % 5][y]) & _MASK
            state[0][0] ^= _RC[rnd]
    out = b""
    for y in range(5):
        for x in range(5):
            out += state[x][y].to_bytes(8, "little")
    return out[:32]


# --------------------------------------------------------------------------
# Address validation per family
# --------------------------------------------------------------------------

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58decode(text: str) -> bytes | None:
    if not text or any(ch not in _B58 for ch in text):
        return None
    num = 0
    for ch in text:
        num = num * 58 + _B58.index(ch)
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    pad = len(text) - len(text.lstrip("1"))
    return b"\x00" * pad + raw


def eip55_checksum(address: str) -> str:
    """EIP-55 mixed-case checksum encoding of a 0x address."""
    lower = address.lower().removeprefix("0x")
    digest = keccak256(lower.encode()).hex()
    return "0x" + "".join(
        ch.upper() if ch in "abcdef" and int(digest[i], 16) >= 8 else ch
        for i, ch in enumerate(lower))


def is_valid_evm_address(address: str) -> bool:
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", address or ""):
        return False
    body = address[2:]
    if body.islower() or body.isupper():
        return True  # no checksum embedded
    return eip55_checksum(address) == address


def is_valid_solana_address(address: str) -> bool:
    raw = _b58decode(address or "")
    return raw is not None and len(raw) == 32


_BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32_polymod(values) -> int:
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            if (top >> i) & 1:
                chk ^= gen[i]
    return chk


def is_valid_bitcoin_address(address: str) -> bool:
    address = (address or "").strip()
    if address.lower().startswith(("bc1", "tb1")):
        text = address.lower()
        hrp, _, data = text.rpartition("1")
        if hrp not in ("bc", "tb") or len(data) < 6:
            return False
        if any(ch not in _BECH32 for ch in data):
            return False
        values = [ord(c) >> 5 for c in hrp] + [0] \
            + [ord(c) & 31 for c in hrp] \
            + [_BECH32.index(ch) for ch in data]
        return _bech32_polymod(values) in (1, 0x2BC830A3)  # bech32/bech32m
    raw = _b58decode(address)
    if raw is None or len(raw) != 25 or raw[0] not in (0x00, 0x05):
        return False
    digest = hashlib.sha256(hashlib.sha256(raw[:-4]).digest()).digest()
    return digest[:4] == raw[-4:]


def validate_address(chain: str, address: str) -> str:
    """Return the normalized address or raise ValueError."""
    info = chain_info(chain)
    address = (address or "").strip()
    family = info["family"]
    ok = {
        "stellar": is_valid_stellar_address,
        "evm": is_valid_evm_address,
        "solana": is_valid_solana_address,
        "bitcoin": is_valid_bitcoin_address,
    }[family](address)
    if not ok:
        raise ValueError(
            f"invalid {info['name']} address: {address!r} "
            f"(checksum/format check failed — sending here could lose funds)")
    if family == "evm":
        return eip55_checksum(address)
    return address


# --------------------------------------------------------------------------
# Payment URIs + deposit instructions
# --------------------------------------------------------------------------

def _to_base_units(amount: Decimal, decimals: int) -> int:
    scaled = amount * (10 ** decimals)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"amount has too many decimal places "
                         f"(max {decimals} for this asset)")
    return int(scaled)


def payment_uri(chain: str, address: str, amount=None, asset: str = None,
                memo: str = "", label: str = "") -> str:
    """Standard wallet URI for a deposit to ``address`` on ``chain``."""
    info = chain_info(chain)
    address = validate_address(chain, address)
    asset = (asset or info["symbol"]).upper()
    if asset not in info["assets"]:
        raise ValueError(f"{asset} is not offered on {info['name']} "
                         f"(assets: {', '.join(info['assets'])})")
    amount_dec = parse_amount(amount) if amount not in (None, "") else None
    family = info["family"]

    if family == "stellar":
        return sep7_pay_uri(address, amount_dec, memo or "orbitsplit",
                            asset_code=asset,
                            asset_issuer=KNOWN_ASSETS.get(asset))
    if family == "evm":
        if asset == info["symbol"]:
            uri = f"ethereum:{address}@{info['chain_id']}"
            if amount_dec is not None:
                wei = _to_base_units(amount_dec, 18)
                uri += f"?value={wei}"
            return uri
        # ERC-20 transfer (EIP-681): USDC has 6 decimals everywhere here.
        uri = (f"ethereum:{info['usdc']}@{info['chain_id']}"
               f"/transfer?address={address}")
        if amount_dec is not None:
            uri += f"&uint256={_to_base_units(amount_dec, 6)}"
        return uri
    if family == "solana":
        params = {}
        if amount_dec is not None:
            params["amount"] = fmt_amount(amount_dec)
        if asset == "USDC":
            params["spl-token"] = info["usdc"]
        if label:
            params["label"] = label
        if memo:
            params["memo"] = memo
        query = urllib.parse.urlencode(params)
        return f"solana:{address}" + (f"?{query}" if query else "")
    # bitcoin (BIP-21)
    params = {}
    if amount_dec is not None:
        params["amount"] = fmt_amount(amount_dec)
    if label:
        params["label"] = label
    query = urllib.parse.urlencode(params)
    return f"bitcoin:{address}" + (f"?{query}" if query else "")


def deposit_instruction(chain: str, address: str, amount=None,
                        asset: str = None, memo: str = "") -> dict:
    """Everything a payer needs to deposit, with wrong-chain warnings."""
    info = chain_info(chain)
    address = validate_address(chain, address)
    asset = (asset or info["symbol"]).upper()
    uri = payment_uri(chain, address, amount, asset, memo)
    warnings = [
        f"Send only {asset} on the {info['name']} network "
        f"({info['network']}). Sending on another network can lose funds "
        f"permanently — OrbitSplit cannot recover wrong-chain deposits.",
    ]
    if info["family"] == "evm":
        warnings.append(
            "This address format is shared by all EVM chains; double-check "
            f"your wallet is set to {info['name']} (chain id "
            f"{info['chain_id']}) before signing.")
    if info["family"] == "stellar":
        warnings.append(
            "Include the memo exactly — it is how the agent matches your "
            "deposit to your bill/invoice/goal.")
    return {
        "chain": info["id"], "chain_name": info["name"],
        "network": info["network"], "asset": asset,
        "amount": fmt_amount(parse_amount(amount))
        if amount not in (None, "") else None,
        "address": address, "memo": memo or None, "uri": uri,
        "explorer": info["explorer"], "note": info["note"],
        "warnings": warnings,
        "custody": "OrbitSplit never custodies funds or keys; the deposit "
                   "goes wallet-to-wallet and is only observed/reconciled.",
    }


# --------------------------------------------------------------------------
# Stellar anchor discovery (SEP-24 deposit/withdraw, SEP-31 payments)
# --------------------------------------------------------------------------

TEST_ANCHOR = "https://testanchor.stellar.org"


def anchor_discovery(base: str = TEST_ANCHOR, fetch=None) -> dict:
    """Read an anchor's stellar.toml + SEP-24 /info (live by default).

    Returns the advertised SEP endpoints and which assets the anchor will
    deposit/withdraw. No auth: interactive sessions need a SEP-10 token
    signed in the user's wallet, which OrbitSplit deliberately never holds.
    """
    fetch = fetch or _fetch_text
    toml = fetch(f"{base}/.well-known/stellar.toml")
    endpoints = {}
    for key in ("WEB_AUTH_ENDPOINT", "TRANSFER_SERVER_SEP0024",
                "TRANSFER_SERVER", "DIRECT_PAYMENT_SERVER",
                "ANCHOR_QUOTE_SERVER", "KYC_SERVER"):
        match = re.search(rf'^{key}\s*=\s*"([^"]+)"', toml, re.M)
        if match:
            endpoints[key.lower()] = match.group(1)
    sep24 = endpoints.get("transfer_server_sep0024", f"{base}/sep24")
    info = json.loads(fetch(f"{sep24}/info"))
    return {
        "anchor": base,
        "endpoints": endpoints,
        "sep24_deposit_assets": sorted(info.get("deposit", {})),
        "sep24_withdraw_assets": sorted(info.get("withdraw", {})),
        "sep24_limits": info.get("deposit", {}),
        "fee_enabled": info.get("fee", {}).get("enabled", False),
        "how_it_works": [
            "SEP-10: your wallet signs a challenge to get an auth token "
            "(OrbitSplit never sees your secret key).",
            "SEP-24: POST /transactions/deposit/interactive (or withdraw) "
            "opens the anchor's hosted flow — bank transfer, cash agent, "
            "or card, depending on the anchor and your country.",
            "SEP-31: direct cross-border payments to a receiver's bank/"
            "mobile-money account via the anchor.",
            "SEP-38: firm quotes for asset conversion before you commit.",
        ],
        "interactive_deposit_url": f"{sep24}/transactions/deposit/interactive",
        "interactive_withdraw_url": f"{sep24}/transactions/withdraw/interactive",
    }


def _fetch_text(url: str) -> str:
    import http.client
    last_exc = None
    for _ in range(3):
        req = urllib.request.Request(
            url, headers={"User-Agent": "OrbitSplit/3.0",
                          "Accept-Encoding": "identity"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read().decode()
        except http.client.IncompleteRead as exc:
            if exc.partial:  # toml/info are small; partial is usually whole
                return exc.partial.decode(errors="replace")
            last_exc = exc
        except Exception as exc:  # transient network: retry
            last_exc = exc
    raise last_exc


# --------------------------------------------------------------------------
# QRIS (EMVCo merchant-presented) — demo payloads, not registered
# --------------------------------------------------------------------------

QRIS_DEMO_WARNING = (
    "Demo QRIS payload: spec-shaped EMVCo code with a valid CRC, generated "
    "locally. It is NOT registered with Bank Indonesia and will not settle "
    "in a banking/e-wallet app. Production QRIS needs a merchant account "
    "with a licensed acquirer (PJSP); OrbitSplit only formats the payload."
)


def _tlv(tag: str, value: str) -> str:
    if len(value) > 99:
        raise ValueError(f"QRIS field {tag} too long ({len(value)} chars)")
    return f"{tag}{len(value):02d}{value}"


def crc16_ccitt(data: bytes, init: int = 0xFFFF) -> int:
    crc = init
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 \
                else (crc << 1) & 0xFFFF
    return crc


def qris_payload(merchant_name: str, city: str, amount_idr=None,
                 bill_ref: str = "", merchant_id: str = "ORBITSPLIT-DEMO",
                 mcc: str = "5411", postal_code: str = "") -> str:
    """Build a QRIS (EMVCo) merchant-presented payload string.

    Dynamic (amount embedded) when ``amount_idr`` is given, static
    otherwise. Merchant account block uses the QRIS global unique
    identifier ID.CO.QRIS.WWW with a placeholder acquirer/merchant id —
    see QRIS_DEMO_WARNING.
    """
    name = (merchant_name or "").strip().upper()[:25]
    city = (city or "").strip().upper()[:15]
    if not name or not city:
        raise ValueError("merchant name and city are required for QRIS")
    dynamic = amount_idr not in (None, "")
    merchant_account = (
        _tlv("00", "ID.CO.QRIS.WWW")
        + _tlv("01", "936009143")          # placeholder acquirer id (demo)
        + _tlv("02", merchant_id[:32])     # placeholder merchant id (demo)
        + _tlv("03", "UMI"))
    payload = (
        _tlv("00", "01")                                # payload format
        + _tlv("01", "12" if dynamic else "11")         # dynamic / static
        + _tlv("26", merchant_account)                  # QRIS merchant acct
        + _tlv("52", mcc)                               # merchant category
        + _tlv("53", "360"))                            # currency: IDR
    if dynamic:
        try:
            amount = Decimal(str(amount_idr))
        except InvalidOperation as exc:
            raise ValueError(f"invalid QRIS amount: {amount_idr!r}") from exc
        if amount <= 0 or amount != amount.to_integral_value():
            raise ValueError("QRIS amount must be a positive whole rupiah")
        payload += _tlv("54", str(int(amount)))
    payload += _tlv("58", "ID") + _tlv("59", name) + _tlv("60", city)
    if postal_code:
        payload += _tlv("61", postal_code.strip()[:10])
    if bill_ref:
        payload += _tlv("62", _tlv("01", bill_ref.strip()[:25]))
    payload += "6304"
    return payload + f"{crc16_ccitt(payload.encode()):04X}"


def parse_qris(payload: str) -> dict:
    """Parse + CRC-verify an EMVCo/QRIS payload into its fields."""
    payload = (payload or "").strip()
    fields, pos = {}, 0
    while pos + 4 <= len(payload):
        tag, length = payload[pos:pos + 2], payload[pos + 2:pos + 4]
        if not length.isdigit():
            raise ValueError(f"bad QRIS length at {pos}")
        end = pos + 4 + int(length)
        fields[tag] = payload[pos + 4:end]
        pos = end
    if pos != len(payload) or "63" not in fields:
        raise ValueError("truncated QRIS payload")
    expected = f"{crc16_ccitt(payload[:-4].encode()):04X}"
    return {"fields": fields, "crc_valid": fields["63"].upper() == expected,
            "dynamic": fields.get("01") == "12",
            "amount_idr": fields.get("54"),
            "merchant": fields.get("59"), "city": fields.get("60")}


# --------------------------------------------------------------------------
# Transfer records (deposit / withdrawal requests across rails)
# --------------------------------------------------------------------------

@dataclass
class Transfer:
    id: str
    kind: str                 # deposit | withdrawal
    chain: str                # chain id, or "qris" / "anchor"
    asset: str
    amount: str
    address: str = ""         # destination (withdrawal) / deposit address
    memo: str = ""
    status: str = "planned"   # planned -> awaiting -> sent -> confirmed
    tx_hash: str | None = None
    uri: str = ""
    note: str = ""
    created_at: int = 0
    history: list = field(default_factory=list)

    def to_dict(self, base: str = "") -> dict:
        return {**self.__dict__, "url": f"{base}/transfer/{self.id}"}


def create_transfer(store: Store, kind: str, chain: str, amount,
                    address: str = "", asset: str = None, memo: str = "",
                    note: str = "", merchant_name: str = "",
                    city: str = "") -> Transfer:
    kind = (kind or "").strip().lower()
    if kind not in ("deposit", "withdrawal"):
        raise ValueError("kind must be deposit or withdrawal")
    chain = (chain or "").strip().lower()
    now = int(time.time())
    if chain == "qris":
        if kind != "deposit":
            raise ValueError("QRIS is a deposit (pay-in) rail only")
        payload = qris_payload(merchant_name or "ORBITSPLIT",
                               city or "JAKARTA", amount,
                               bill_ref=memo or f"OS-{new_id()}")
        transfer = Transfer(
            id=new_id(), kind=kind, chain="qris", asset="IDR",
            amount=fmt_amount(parse_amount(amount)), memo=memo,
            status="awaiting", uri=payload,
            note=note or QRIS_DEMO_WARNING, created_at=now,
            history=[{"at": now, "status": "awaiting",
                      "detail": "QRIS demo payload issued"}])
    else:
        info = chain_info(chain)
        asset = (asset or info["symbol"]).upper()
        instruction = deposit_instruction(chain, address, amount, asset, memo)
        transfer = Transfer(
            id=new_id(), kind=kind, chain=chain, asset=asset,
            amount=instruction["amount"], address=instruction["address"],
            memo=memo, status="awaiting" if kind == "deposit" else "planned",
            uri=instruction["uri"], note=note, created_at=now,
            history=[{"at": now,
                      "status": "awaiting" if kind == "deposit" else "planned",
                      "detail": f"{kind} via {info['name']} "
                                f"({info['network']})"}])
    store.put("transfers", transfer)
    return transfer


def advance_transfer(store: Store, transfer: Transfer, status: str,
                     tx_hash: str = "") -> Transfer:
    order = ["planned", "awaiting", "sent", "confirmed"]
    status = (status or "").strip().lower()
    if status not in order:
        raise ValueError(f"status must be one of {order}")
    if order.index(status) < order.index(transfer.status):
        raise ValueError(f"cannot move transfer backwards "
                         f"({transfer.status} -> {status})")
    transfer.status = status
    if tx_hash:
        transfer.tx_hash = tx_hash.strip()
    transfer.history.append({"at": int(time.time()), "status": status,
                             "detail": tx_hash or "status update"})
    store.put("transfers", transfer)
    return transfer
