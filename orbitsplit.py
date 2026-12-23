"""OrbitSplit core: group payments on Stellar, reconciled by an agent.

A bill is split into shares (equal, weighted, or explicit amounts). Every
share gets a unique text memo and a SEP-7 payment URI. The agent polls
Horizon for payments to the receiver, matches asset + memo, sums partial
payments, and marks shares pending / partial / paid with transaction
hashes as receipts. No custodian, no escrow contract for the core flow:
payers pay the receiver directly on Stellar, OrbitSplit only watches.

Other group-payment modules (invoices, savings goals, bulk payouts,
claimable-balance escrow) live in ``modules.py`` and reuse the helpers
here: asset handling, SEP-7 URIs, Horizon fetching, and the JSON store.
"""
from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

HORIZON_TESTNET = "https://horizon-testnet.stellar.org"
STROOP = Decimal("0.0000001")  # smallest Stellar unit (1e-7)
STROOPS = STROOP  # backwards-compatible alias

# Circle's USDC issuer on Stellar testnet (verified against Horizon).
USDC_TESTNET_ISSUER = "GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5"
KNOWN_ASSETS = {"XLM": None, "USDC": USDC_TESTNET_ISSUER}


# --------------------------------------------------------------------------
# Amounts, addresses, assets
# --------------------------------------------------------------------------

def parse_amount(value, *, allow_zero: bool = False) -> Decimal:
    """Parse a positive, stroop-exact amount (max 7 decimal places)."""
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"invalid amount: {value!r}") from exc
    if amount != amount.quantize(STROOP):
        raise ValueError(f"amount {value!r} has more than 7 decimal places")
    if amount < 0 or (amount == 0 and not allow_zero):
        raise ValueError("amount must be positive")
    return amount


def fmt_amount(value) -> str:
    """Decimal -> compact string ('20', '10.5', '0.0000001')."""
    d = Decimal(str(value)).normalize()
    return f"{d:f}"


def to_stroops(amount: Decimal) -> int:
    return int((amount / STROOP).to_integral_value())


def from_stroops(stroops: int) -> Decimal:
    return (Decimal(stroops) * STROOP).quantize(STROOP)


def is_valid_stellar_address(address: str) -> bool:
    """Full StrKey check: base32, version byte, CRC16-XModem checksum."""
    if not isinstance(address, str) or len(address) != 56:
        return False
    try:
        raw = base64.b32decode(address)
    except (binascii.Error, ValueError):
        return False
    if len(raw) != 35 or raw[0] != 48:  # 48 = ed25519 public key version
        return False
    return binascii.crc_hqx(raw[:-2], 0) == int.from_bytes(raw[-2:], "little")


def require_address(address: str, label: str = "address") -> str:
    address = (address or "").strip()
    if not is_valid_stellar_address(address):
        raise ValueError(f"invalid Stellar {label}: {address!r}")
    return address


def resolve_asset(code: str | None, issuer: str | None) -> tuple[str, str | None]:
    """Normalize an asset selection. XLM is native; USDC defaults to
    Circle's testnet issuer; any other code needs an explicit issuer."""
    code = (code or "XLM").strip().upper()
    issuer = (issuer or "").strip() or None
    if code == "XLM":
        return "XLM", None
    if not (1 <= len(code) <= 12 and code.isalnum()):
        raise ValueError(f"invalid asset code: {code!r}")
    if issuer is None:
        issuer = KNOWN_ASSETS.get(code)
    if issuer is None:
        raise ValueError(f"asset {code} needs an issuer address")
    return code, require_address(issuer, "asset issuer")


def payment_matches_asset(payment: dict, code: str, issuer: str | None) -> bool:
    if code == "XLM":
        return payment.get("asset") == "native"
    return (payment.get("asset_code") == code
            and payment.get("asset_issuer") == issuer)


def parse_deadline(value) -> int | None:
    """Accept epoch seconds, an ISO date ('2026-12-30', end of day UTC),
    or an ISO datetime; return epoch seconds or None."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    try:
        if len(text) == 10:  # date only -> end of that day, UTC
            dt = datetime.fromisoformat(text).replace(
                hour=23, minute=59, second=59, tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError(f"invalid deadline: {value!r}") from exc
    return int(dt.timestamp())


def fmt_deadline(epoch: int | None) -> str | None:
    if not epoch:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%d %b %Y %H:%M UTC")


# --------------------------------------------------------------------------
# Splitting: equal, weighted ("Ava:2, Mateo:1"), explicit ("Ava=20")
# --------------------------------------------------------------------------

def parse_participants(spec) -> list[dict]:
    """Normalize a participant spec into [{name, weight|None, amount|None}].

    Accepts a comma-separated string ('Ava:2, Mateo:1, Yuki' for weights,
    'Ava=20, Mateo=10' for explicit amounts, mixed allowed), a list of
    names, or a list of dicts with name/weight/amount keys (JSON API).
    """
    entries: list[dict] = []
    if isinstance(spec, str):
        tokens = [t.strip() for t in spec.split(",") if t.strip()]
        raw = []
        for token in tokens:
            if "=" in token:
                name, _, amount = token.partition("=")
                raw.append({"name": name.strip(), "amount": amount.strip()})
            elif ":" in token or "*" in token:
                sep = ":" if ":" in token else "*"
                name, _, weight = token.partition(sep)
                raw.append({"name": name.strip(), "weight": weight.strip()})
            else:
                raw.append({"name": token})
    elif isinstance(spec, (list, tuple)):
        raw = [{"name": p} if isinstance(p, str) else dict(p) for p in spec]
    else:
        raise ValueError("participants must be a string or a list")

    for item in raw:
        name = str(item.get("name", "")).strip()
        if not name:
            raise ValueError("every participant needs a name")
        weight = item.get("weight")
        amount = item.get("amount")
        if weight is not None and amount is not None:
            raise ValueError(f"{name}: give a weight or an amount, not both")
        entries.append({
            "name": name,
            "weight": parse_amount(weight) if weight is not None else None,
            "amount": parse_amount(amount) if amount is not None else None,
        })
    if not entries:
        raise ValueError("at least one participant required")
    return entries


def split_participants(total: Decimal, participants: list[dict]
                       ) -> list[tuple[str, Decimal, str | None]]:
    """Stroop-exact split. Explicit amounts are fixed; the remainder is
    divided by weight using largest-remainder rounding so shares always
    sum exactly to ``total``. Returns (name, amount, weight-as-string)."""
    total = parse_amount(total)
    explicit = [p for p in participants if p["amount"] is not None]
    weighted = [(i, p) for i, p in enumerate(participants)
                if p["amount"] is None]
    fixed = sum((p["amount"] for p in explicit), Decimal(0))
    if fixed > total:
        raise ValueError(
            f"explicit shares sum to {fmt_amount(fixed)}, more than the "
            f"total {fmt_amount(total)}")
    if not weighted and fixed != total:
        raise ValueError(
            f"explicit shares sum to {fmt_amount(fixed)}, but the total "
            f"is {fmt_amount(total)}")
    remainder = total - fixed
    if weighted and remainder == 0:
        raise ValueError("explicit shares already cover the whole total; "
                         "weighted participants would get nothing")

    amounts: dict[int, Decimal] = {}
    for i, p in enumerate(participants):
        if p["amount"] is not None:
            amounts[i] = p["amount"]
    if weighted:
        weights = [p["weight"] or Decimal(1) for _, p in weighted]
        weight_sum = sum(weights)
        pool = to_stroops(remainder)
        exact = [Decimal(pool) * w / weight_sum for w in weights]
        floors = [int(e) for e in exact]  # floor for positive values
        leftover = pool - sum(floors)
        # Largest fractional remainder first; ties keep participant order.
        order = sorted(range(len(weighted)),
                       key=lambda i: (-(exact[i] - floors[i]), i))
        for i in order[:leftover]:
            floors[i] += 1
        for (index, _), stroops in zip(weighted, floors):
            amounts[index] = from_stroops(stroops)

    result = []
    for i, p in enumerate(participants):
        if amounts[i] <= 0:
            raise ValueError(f"share for {p['name']} would be zero; "
                             "increase the total or adjust the weights")
        weight = p["weight"] if p["amount"] is None else None
        result.append((p["name"], amounts[i],
                       fmt_amount(weight) if weight else None))
    assert sum(a for _, a, _ in result) == total
    return result


def split_amount(total: Decimal, names: list[str]) -> list[tuple[str, Decimal]]:
    """Equal split (backwards-compatible helper)."""
    parts = parse_participants(names)
    return [(name, amount) for name, amount, _ in split_participants(total, parts)]


def make_memo(prefix: str, ident: str, index: int | None = None) -> str:
    # Stellar text memos are capped at 28 bytes.
    memo = f"{prefix}-{ident}" + (f"-{index}" if index is not None else "")
    assert len(memo.encode()) <= 28, memo
    return memo


def sep7_pay_uri(destination: str, amount: Decimal | None, memo: str,
                 asset_code: str = "XLM",
                 asset_issuer: str | None = None) -> str:
    """SEP-7 `web+stellar:pay` URI any Stellar wallet can open."""
    params = {"destination": destination}
    if amount is not None:
        params["amount"] = fmt_amount(amount)
    if asset_code != "XLM":
        params["asset_code"] = asset_code
        params["asset_issuer"] = asset_issuer or ""
    params["memo"] = memo
    params["memo_type"] = "MEMO_TEXT"
    return "web+stellar:pay?" + urllib.parse.urlencode(params)


# --------------------------------------------------------------------------
# Bill model
# --------------------------------------------------------------------------

@dataclass
class Share:
    name: str
    amount: str                       # Decimal as string
    memo: str
    status: str = "pending"           # pending | partial | paid
    tx_hash: str | None = None        # most recent payment tx
    paid_at: str | None = None        # when the share became fully paid
    weight: str | None = None
    paid_amount: str = "0"
    payments: list = field(default_factory=list)  # [{tx_hash, amount, from, created_at}]

    def __post_init__(self):
        # Migrate pre-v2 records: a paid share with no payment list.
        if self.status == "paid" and not self.payments:
            self.paid_amount = self.amount
            if self.tx_hash:
                self.payments = [{"tx_hash": self.tx_hash,
                                  "amount": self.amount, "from": None,
                                  "created_at": self.paid_at}]

    @property
    def amount_dec(self) -> Decimal:
        return Decimal(self.amount)

    @property
    def paid_dec(self) -> Decimal:
        return Decimal(self.paid_amount)

    @property
    def remaining(self) -> Decimal:
        return max(Decimal(0), self.amount_dec - self.paid_dec)

    @property
    def overpaid(self) -> Decimal:
        return max(Decimal(0), self.paid_dec - self.amount_dec)

    def refresh_status(self) -> None:
        if self.paid_dec >= self.amount_dec:
            self.status = "paid"
        elif self.paid_dec > 0:
            self.status = "partial"
        else:
            self.status = "pending"


@dataclass
class Bill:
    id: str
    title: str
    receiver: str                     # Stellar public key (G...)
    total: str
    created_at: int
    shares: list[Share]
    asset_code: str = "XLM"
    asset_issuer: str | None = None
    deadline: int | None = None       # epoch seconds
    note: str = ""

    @property
    def asset(self) -> str:
        return self.asset_code

    @property
    def total_dec(self) -> Decimal:
        return Decimal(self.total)

    @property
    def paid_total(self) -> Decimal:
        """Everything actually received, including overpayments."""
        return sum((s.paid_dec for s in self.shares), Decimal(0))

    @property
    def remaining_total(self) -> Decimal:
        return sum((s.remaining for s in self.shares), Decimal(0))

    @property
    def overpaid_total(self) -> Decimal:
        return sum((s.overpaid for s in self.shares), Decimal(0))

    @property
    def progress(self) -> float:
        if not self.total_dec:
            return 0.0
        return min(100.0, float(self.paid_total / self.total_dec * 100))

    @property
    def settled(self) -> bool:
        return all(s.status == "paid" for s in self.shares)

    def is_overdue(self, now: int | None = None) -> bool:
        return bool(self.deadline and not self.settled
                    and (now or int(time.time())) > self.deadline)

    def status_label(self, now: int | None = None) -> str:
        if self.settled:
            return "settled"
        if self.is_overdue(now):
            return "overdue"
        if self.paid_total > 0:
            return "partial"
        return "open"

    def share_uri(self, share: Share, amount: Decimal | None = None) -> str:
        """SEP-7 link for what is still owed (or an explicit amount)."""
        due = share.remaining if amount is None else amount
        return sep7_pay_uri(self.receiver, due if due > 0 else share.amount_dec,
                            share.memo, self.asset_code, self.asset_issuer)

    def to_dict(self, base_url: str = "") -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "receiver": self.receiver,
            "total": fmt_amount(self.total),
            "asset_code": self.asset_code,
            "asset_issuer": self.asset_issuer,
            "created_at": self.created_at,
            "deadline": self.deadline,
            "deadline_label": fmt_deadline(self.deadline),
            "note": self.note,
            "status": self.status_label(),
            "settled": self.settled,
            "overdue": self.is_overdue(),
            "paid_total": fmt_amount(self.paid_total),
            "remaining_total": fmt_amount(self.remaining_total),
            "overpaid_total": fmt_amount(self.overpaid_total),
            "progress": round(self.progress, 2),
            "url": f"{base_url}/bill/{self.id}" if base_url else f"/bill/{self.id}",
            "shares": [{
                "name": s.name,
                "amount": fmt_amount(s.amount),
                "weight": s.weight,
                "memo": s.memo,
                "status": s.status,
                "paid_amount": fmt_amount(s.paid_dec),
                "remaining": fmt_amount(s.remaining),
                "overpaid": fmt_amount(s.overpaid),
                "tx_hash": s.tx_hash,
                "paid_at": s.paid_at,
                "payments": s.payments,
                "sep7_uri": self.share_uri(s),
            } for s in self.shares],
        }


# --------------------------------------------------------------------------
# Store (SQLite, one JSON document per record)
# --------------------------------------------------------------------------

_TABLES = ("bills", "invoices", "goals", "payouts", "escrows", "transfers")


class Store:
    def __init__(self, path: str | Path = "orbitsplit.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        for table in _TABLES:
            self.db.execute(
                f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, data TEXT)")
        self.db.commit()

    # generic ------------------------------------------------------------
    def put(self, table: str, obj) -> None:
        assert table in _TABLES
        self.db.execute(f"INSERT OR REPLACE INTO {table} VALUES (?, ?)",
                        (obj.id, json.dumps(asdict(obj))))
        self.db.commit()

    def fetch(self, table: str, ident: str, cls):
        assert table in _TABLES
        row = self.db.execute(f"SELECT data FROM {table} WHERE id=?",
                              (ident,)).fetchone()
        return self._load(row[0], cls) if row else None

    def list(self, table: str, cls) -> list:
        assert table in _TABLES
        rows = self.db.execute(f"SELECT data FROM {table} ORDER BY rowid DESC")
        return [self._load(r[0], cls) for r in rows]

    @staticmethod
    def _load(raw: str, cls):
        data = json.loads(raw)
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in data.items() if k in known}
        for key, item_cls in (("shares", Share),):
            if key in data:
                item_fields = {f.name for f in fields(item_cls)}
                data[key] = [item_cls(**{k: v for k, v in item.items()
                                         if k in item_fields})
                             for item in data[key]]
        return cls(**data)

    # bills (original API) ----------------------------------------------
    def save(self, bill: Bill) -> None:
        self.put("bills", bill)

    def get(self, bill_id: str) -> Bill | None:
        return self.fetch("bills", bill_id, Bill)

    def all(self) -> list[Bill]:
        return self.list("bills", Bill)


def new_id() -> str:
    return secrets.token_hex(4)


def create_bill(store: Store, title: str, receiver: str, total,
                participants, asset_code: str = "XLM",
                asset_issuer: str | None = None, deadline=None,
                note: str = "") -> Bill:
    title = (title or "").strip()
    if not title:
        raise ValueError("title is required")
    receiver = require_address(receiver, "receiver address")
    code, issuer = resolve_asset(asset_code, asset_issuer)
    total_dec = parse_amount(total)
    parts = parse_participants(participants)
    bill_id = new_id()
    shares = [Share(name=name, amount=fmt_amount(amount), weight=weight,
                    memo=make_memo("os", bill_id, i))
              for i, (name, amount, weight)
              in enumerate(split_participants(total_dec, parts))]
    bill = Bill(id=bill_id, title=title, receiver=receiver,
                total=fmt_amount(total_dec), created_at=int(time.time()),
                shares=shares, asset_code=code, asset_issuer=issuer,
                deadline=parse_deadline(deadline), note=(note or "").strip())
    store.save(bill)
    return bill


# --------------------------------------------------------------------------
# Horizon + reconciliation agent
# --------------------------------------------------------------------------

def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "OrbitSplit/2.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fetch_account_payments(account: str, horizon: str = HORIZON_TESTNET,
                           limit: int = 200) -> list[dict]:
    """Recent payment operations touching `account` (in and out), each
    with its transaction memo and full asset identity."""
    url = (f"{horizon}/accounts/{account}/payments"
           f"?order=desc&limit={limit}&join=transactions")
    try:
        records = _get_json(url)["_embedded"]["records"]
    except urllib.error.HTTPError as exc:
        if exc.code == 404:  # account not funded yet -> no payments
            return []
        raise
    out = []
    for rec in records:
        if rec.get("type") != "payment":
            continue
        tx = rec.get("transaction") or {}
        out.append({
            "amount": rec["amount"],
            "asset": rec.get("asset_type"),
            "asset_code": rec.get("asset_code"),
            "asset_issuer": rec.get("asset_issuer"),
            "from": rec.get("from"),
            "to": rec.get("to"),
            "memo": tx.get("memo"),
            "memo_type": tx.get("memo_type"),
            "tx_hash": rec["transaction_hash"],
            "created_at": rec["created_at"],
        })
    return out


def fetch_payments(receiver: str, horizon: str = HORIZON_TESTNET,
                   limit: int = 200) -> list[dict]:
    """Payments into `receiver` only (original API)."""
    return [p for p in fetch_account_payments(receiver, horizon, limit)
            if p["to"] == receiver]


def _payment_key(p: dict) -> tuple:
    return (p.get("tx_hash"), p.get("from"), p.get("to"),
            fmt_amount(p.get("amount", "0")))


def apply_payments(record_payments: list, paid_amount: str,
                   candidates: list[dict]) -> tuple[str, list, bool]:
    """Merge unseen candidate payments into a record's payment list.

    Returns (new paid_amount, payments sorted by time, changed?). This is
    what makes partial payments and overpayments first-class: every
    matching on-chain payment counts exactly once, however many arrive.
    """
    seen = {_payment_key(p) for p in record_payments}
    changed = False
    for p in sorted(candidates, key=lambda x: x.get("created_at") or ""):
        if _payment_key(p) in seen:
            continue
        seen.add(_payment_key(p))
        record_payments.append({
            "tx_hash": p["tx_hash"], "amount": fmt_amount(p["amount"]),
            "from": p.get("from"), "to": p.get("to"),
            "created_at": p.get("created_at"),
        })
        changed = True
    record_payments.sort(key=lambda x: x.get("created_at") or "")
    total = sum((Decimal(p["amount"]) for p in record_payments), Decimal(0))
    return fmt_amount(total), record_payments, changed


def reconcile(store: Store, bill: Bill, horizon: str = HORIZON_TESTNET,
              payments: list[dict] | None = None) -> list[Share]:
    """Agent step: match on-chain payments to shares by asset + memo and
    sum them (partials and overpayments included). Returns shares whose
    recorded payments changed in this run."""
    if payments is None:
        payments = fetch_payments(bill.receiver, horizon)
    changed_shares: list[Share] = []
    for share in bill.shares:
        candidates = [p for p in payments
                      if p.get("memo") == share.memo
                      and payment_matches_asset(p, bill.asset_code,
                                                bill.asset_issuer)]
        if not candidates:
            continue
        paid_amount, share.payments, changed = apply_payments(
            share.payments, share.paid_amount, candidates)
        if not changed:
            continue
        share.paid_amount = paid_amount
        share.tx_hash = share.payments[-1]["tx_hash"]
        share.refresh_status()
        if share.status == "paid" and not share.paid_at:
            running = Decimal(0)
            for p in share.payments:
                running += Decimal(p["amount"])
                if running >= share.amount_dec:
                    share.paid_at = p.get("created_at")
                    break
        changed_shares.append(share)
    if changed_shares:
        store.save(bill)
    return changed_shares


# --------------------------------------------------------------------------
# Reminders, group-chat summary, CSV
# --------------------------------------------------------------------------

def reminder_lines(bill: Bill, now: int | None = None) -> list[str]:
    """Escalating nag lines: friendly -> due soon -> overdue."""
    now = now or int(time.time())
    lines = []
    for share in bill.shares:
        if share.status == "paid":
            continue
        owes = f"{fmt_amount(share.remaining)} {bill.asset_code}"
        partial = (f" (already paid {fmt_amount(share.paid_dec)} of "
                   f"{fmt_amount(share.amount_dec)})"
                   if share.status == "partial" else "")
        if bill.deadline and now > bill.deadline:
            days = max(1, (now - bill.deadline) // 86400)
            lines.append(f"🔥 OVERDUE {days}d — {bill.title}: {share.name} "
                         f"still owes {owes}{partial} (memo {share.memo}). "
                         "Please settle today.")
        elif bill.deadline and bill.deadline - now <= 86400:
            hours = max(1, (bill.deadline - now) // 3600)
            lines.append(f"⏰ Due in ~{hours}h — {bill.title}: {share.name} "
                         f"owes {owes}{partial} (memo {share.memo})")
        elif share.status == "partial":
            lines.append(f"💸 {bill.title}: {share.name} paid part, "
                         f"{owes} left (memo {share.memo})")
        else:
            lines.append(f"⏳ {bill.title}: {share.name} still owes {owes} "
                         f"(memo {share.memo})")
    return lines


def summary_text(bill: Bill, base_url: str = "") -> str:
    """Copy-paste 'who owes what' block for the group chat."""
    icons = {"paid": "✅", "partial": "🟡", "pending": "⏳"}
    lines = [f"🧾 {bill.title} — {fmt_amount(bill.total)} {bill.asset_code} "
             f"({bill.progress:.0f}% collected)"]
    for s in bill.shares:
        if s.status == "paid":
            extra = (f" (+{fmt_amount(s.overpaid)} overpaid)"
                     if s.overpaid else "")
            lines.append(f"{icons[s.status]} {s.name}: "
                         f"{fmt_amount(s.amount_dec)} {bill.asset_code} paid{extra}")
        elif s.status == "partial":
            lines.append(f"{icons[s.status]} {s.name}: paid "
                         f"{fmt_amount(s.paid_dec)}, still owes "
                         f"{fmt_amount(s.remaining)} {bill.asset_code} "
                         f"(memo {s.memo})")
        else:
            lines.append(f"{icons[s.status]} {s.name}: owes "
                         f"{fmt_amount(s.amount_dec)} {bill.asset_code} "
                         f"(memo {s.memo})")
    if bill.deadline:
        label = "⚠️ OVERDUE since" if bill.is_overdue() else "Deadline"
        lines.append(f"{label}: {fmt_deadline(bill.deadline)}")
    lines.append(f"Pay to: {bill.receiver}")
    if base_url:
        lines.append(f"Details + pay links: {base_url}/bill/{bill.id}")
    return "\n".join(lines)


def bill_csv(bill: Bill) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["bill_id", "title", "asset_code", "asset_issuer",
                     "receiver", "name", "weight", "share_amount",
                     "paid_amount", "remaining", "overpaid", "status",
                     "memo", "tx_hash", "paid_at", "sep7_uri"])
    for s in bill.shares:
        writer.writerow([bill.id, bill.title, bill.asset_code,
                         bill.asset_issuer or "", bill.receiver, s.name,
                         s.weight or "", fmt_amount(s.amount_dec),
                         fmt_amount(s.paid_dec), fmt_amount(s.remaining),
                         fmt_amount(s.overpaid), s.status, s.memo,
                         s.tx_hash or "", s.paid_at or "", bill.share_uri(s)])
    return buf.getvalue()
