"""OrbitSplit core: split-bill logic + Stellar testnet reconciliation agent.

A bill is split into shares. Every share gets a unique text memo and a
SEP-7 payment URI. The agent polls Horizon for payments to the receiver,
matches amount + memo, and marks shares paid with the transaction hash as
the receipt. No custodian, no escrow contract: payers pay the receiver
directly on Stellar, OrbitSplit only watches and reconciles.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

HORIZON_TESTNET = "https://horizon-testnet.stellar.org"
STROOPS = Decimal("0.0000001")  # smallest XLM unit


def split_amount(total: Decimal, names: list[str]) -> list[tuple[str, Decimal]]:
    """Split `total` XLM equally; rounding remainder goes to the first share
    so the shares always sum exactly to the total."""
    if not names:
        raise ValueError("at least one participant required")
    if total <= 0:
        raise ValueError("total must be positive")
    each = (total / len(names)).quantize(STROOPS, rounding=ROUND_DOWN)
    shares = [each] * len(names)
    shares[0] += total - each * len(names)
    return list(zip(names, shares))


def make_memo(bill_id: str, index: int) -> str:
    # Stellar text memos are capped at 28 bytes.
    memo = f"os-{bill_id}-{index}"
    assert len(memo.encode()) <= 28
    return memo


def sep7_pay_uri(destination: str, amount: Decimal, memo: str) -> str:
    """SEP-7 `web+stellar:pay` URI any Stellar wallet can open."""
    q = urllib.parse.urlencode({
        "destination": destination,
        "amount": f"{amount:.7f}".rstrip("0").rstrip("."),
        "memo": memo,
        "memo_type": "MEMO_TEXT",
    })
    return f"web+stellar:pay?{q}"


@dataclass
class Share:
    name: str
    amount: str          # Decimal as string
    memo: str
    status: str = "pending"   # pending | paid
    tx_hash: str | None = None
    paid_at: str | None = None


@dataclass
class Bill:
    id: str
    title: str
    receiver: str        # Stellar public key (G...)
    total: str
    created_at: int
    shares: list[Share]

    @property
    def paid_total(self) -> Decimal:
        return sum(Decimal(s.amount) for s in self.shares if s.status == "paid")

    @property
    def progress(self) -> float:
        t = Decimal(self.total)
        return float(self.paid_total / t * 100) if t else 0.0

    @property
    def settled(self) -> bool:
        return all(s.status == "paid" for s in self.shares)


class Store:
    def __init__(self, path: str | Path = "orbitsplit.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS bills (id TEXT PRIMARY KEY, data TEXT)")
        self.db.commit()

    def save(self, bill: Bill) -> None:
        self.db.execute("INSERT OR REPLACE INTO bills VALUES (?, ?)",
                        (bill.id, json.dumps(asdict(bill))))
        self.db.commit()

    def get(self, bill_id: str) -> Bill | None:
        row = self.db.execute("SELECT data FROM bills WHERE id=?",
                              (bill_id,)).fetchone()
        return self._load(row[0]) if row else None

    def all(self) -> list[Bill]:
        rows = self.db.execute("SELECT data FROM bills ORDER BY rowid DESC")
        return [self._load(r[0]) for r in rows]

    @staticmethod
    def _load(raw: str) -> Bill:
        d = json.loads(raw)
        d["shares"] = [Share(**s) for s in d["shares"]]
        return Bill(**d)


def create_bill(store: Store, title: str, receiver: str,
                total: Decimal, names: list[str]) -> Bill:
    bill_id = secrets.token_hex(4)
    shares = [Share(name=n, amount=str(a), memo=make_memo(bill_id, i))
              for i, (n, a) in enumerate(split_amount(total, names))]
    bill = Bill(id=bill_id, title=title, receiver=receiver,
                total=str(total), created_at=int(time.time()), shares=shares)
    store.save(bill)
    return bill


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "OrbitSplit/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fetch_payments(receiver: str, horizon: str = HORIZON_TESTNET,
                   limit: int = 100) -> list[dict]:
    """Recent payment operations into `receiver`, with their tx memo."""
    url = (f"{horizon}/accounts/{receiver}/payments"
           f"?order=desc&limit={limit}&join=transactions")
    records = _get_json(url)["_embedded"]["records"]
    out = []
    for rec in records:
        if rec.get("type") != "payment" or rec.get("to") != receiver:
            continue
        tx = rec.get("transaction") or {}
        out.append({
            "amount": rec["amount"],
            "asset": rec.get("asset_type"),
            "from": rec.get("from"),
            "memo": tx.get("memo"),
            "memo_type": tx.get("memo_type"),
            "tx_hash": rec["transaction_hash"],
            "created_at": rec["created_at"],
        })
    return out


def reconcile(store: Store, bill: Bill,
              horizon: str = HORIZON_TESTNET) -> list[Share]:
    """Agent step: match on-chain payments to pending shares.

    A share is paid only when a native-XLM payment to the receiver carries
    the share's exact memo AND at least the share amount. Returns the
    shares newly marked paid in this run.
    """
    payments = fetch_payments(bill.receiver, horizon)
    newly: list[Share] = []
    for share in bill.shares:
        if share.status == "paid":
            continue
        for p in payments:
            if (p["memo"] == share.memo and p["asset"] == "native"
                    and Decimal(p["amount"]) >= Decimal(share.amount)):
                share.status = "paid"
                share.tx_hash = p["tx_hash"]
                share.paid_at = p["created_at"]
                newly.append(share)
                break
    if newly:
        store.save(bill)
    return newly
