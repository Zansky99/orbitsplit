"""OrbitSplit modules beyond split bills: invoices, savings goals
(arisan), bulk payout plans, and claimable-balance escrow records.

Same philosophy as the core: OrbitSplit never holds keys or funds.
Payers/senders sign in their own Stellar wallet (SEP-7 links); the agent
reconciles what actually landed on Horizon by asset + memo. Escrow uses
Stellar claimable balances: funds are locked on-chain with a time
predicate, so neither side has to trust OrbitSplit.
"""
from __future__ import annotations

import csv
import io
import time
from dataclasses import dataclass, field
from decimal import Decimal

from orbitsplit import (HORIZON_TESTNET, Store, apply_payments,
                        fetch_account_payments, fetch_payments, fmt_amount,
                        fmt_deadline, make_memo, new_id, parse_amount,
                        parse_deadline, payment_matches_asset, require_address,
                        resolve_asset, sep7_pay_uri)

BASE_FEE_STROOPS = 100  # Stellar base fee per operation


# --------------------------------------------------------------------------
# Invoices
# --------------------------------------------------------------------------

@dataclass
class Invoice:
    id: str
    client: str
    description: str
    receiver: str
    amount: str
    memo: str
    created_at: int
    asset_code: str = "XLM"
    asset_issuer: str | None = None
    due_date: int | None = None
    state: str = "draft"              # draft | sent (paid/overdue derived)
    paid_amount: str = "0"
    payments: list = field(default_factory=list)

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

    @property
    def progress(self) -> float:
        return min(100.0, float(self.paid_dec / self.amount_dec * 100)) \
            if self.amount_dec else 0.0

    def status(self, now: int | None = None) -> str:
        now = now or int(time.time())
        if self.paid_dec >= self.amount_dec:
            return "paid"
        if self.due_date and now > self.due_date and self.state == "sent":
            return "overdue"
        if self.paid_dec > 0:
            return "partial"
        return self.state

    def pay_uri(self) -> str:
        due = self.remaining if self.remaining > 0 else self.amount_dec
        return sep7_pay_uri(self.receiver, due, self.memo,
                            self.asset_code, self.asset_issuer)

    def to_dict(self, base_url: str = "") -> dict:
        return {
            "id": self.id, "client": self.client,
            "description": self.description, "receiver": self.receiver,
            "amount": fmt_amount(self.amount), "asset_code": self.asset_code,
            "asset_issuer": self.asset_issuer, "memo": self.memo,
            "created_at": self.created_at, "due_date": self.due_date,
            "due_label": fmt_deadline(self.due_date),
            "status": self.status(),
            "paid_amount": fmt_amount(self.paid_dec),
            "remaining": fmt_amount(self.remaining),
            "overpaid": fmt_amount(self.overpaid),
            "progress": round(self.progress, 2),
            "payments": self.payments, "sep7_uri": self.pay_uri(),
            "url": f"{base_url}/invoice/{self.id}",
        }


def create_invoice(store: Store, client: str, description: str,
                   receiver: str, amount, asset_code: str = "XLM",
                   asset_issuer: str | None = None, due_date=None,
                   send: bool = False) -> Invoice:
    if not (client or "").strip():
        raise ValueError("client name is required")
    code, issuer = resolve_asset(asset_code, asset_issuer)
    ident = new_id()
    invoice = Invoice(
        id=ident, client=client.strip(), description=(description or "").strip(),
        receiver=require_address(receiver, "receiver address"),
        amount=fmt_amount(parse_amount(amount)), memo=make_memo("inv", ident),
        created_at=int(time.time()), asset_code=code, asset_issuer=issuer,
        due_date=parse_deadline(due_date),
        state="sent" if send else "draft")
    store.put("invoices", invoice)
    return invoice


def reconcile_invoice(store: Store, invoice: Invoice,
                      horizon: str = HORIZON_TESTNET,
                      payments: list[dict] | None = None) -> bool:
    if payments is None:
        payments = fetch_payments(invoice.receiver, horizon)
    candidates = [p for p in payments if p.get("memo") == invoice.memo
                  and payment_matches_asset(p, invoice.asset_code,
                                            invoice.asset_issuer)]
    invoice.paid_amount, invoice.payments, changed = apply_payments(
        invoice.payments, invoice.paid_amount, candidates)
    if changed:
        store.put("invoices", invoice)
    return changed


def invoice_reminder(invoice: Invoice, now: int | None = None) -> str | None:
    status = invoice.status(now)
    if status == "paid" or status == "draft":
        return None
    owes = f"{fmt_amount(invoice.remaining)} {invoice.asset_code}"
    if status == "overdue":
        days = max(1, ((now or int(time.time())) - invoice.due_date) // 86400)
        return (f"🔥 Invoice overdue {days}d — {invoice.client} owes {owes} "
                f"for '{invoice.description}' (memo {invoice.memo})")
    if status == "partial":
        return (f"💸 Invoice part-paid — {invoice.client} still owes {owes} "
                f"(memo {invoice.memo})")
    return (f"🧾 Invoice open — {invoice.client} owes {owes} "
            f"(memo {invoice.memo})")


# --------------------------------------------------------------------------
# Savings goals / arisan
# --------------------------------------------------------------------------

@dataclass
class Goal:
    id: str
    title: str
    receiver: str
    target: str
    memo: str
    created_at: int
    asset_code: str = "XLM"
    asset_issuer: str | None = None
    deadline: int | None = None
    contributions: list = field(default_factory=list)  # payment dicts

    @property
    def target_dec(self) -> Decimal:
        return Decimal(self.target)

    @property
    def collected(self) -> Decimal:
        return sum((Decimal(c["amount"]) for c in self.contributions),
                   Decimal(0))

    @property
    def remaining(self) -> Decimal:
        return max(Decimal(0), self.target_dec - self.collected)

    @property
    def progress(self) -> float:
        return min(100.0, float(self.collected / self.target_dec * 100)) \
            if self.target_dec else 0.0

    @property
    def reached(self) -> bool:
        return self.collected >= self.target_dec

    def is_overdue(self, now: int | None = None) -> bool:
        return bool(self.deadline and not self.reached
                    and (now or int(time.time())) > self.deadline)

    def status(self, now: int | None = None) -> str:
        if self.reached:
            return "reached"
        if self.is_overdue(now):
            return "overdue"
        return "collecting" if self.collected > 0 else "open"

    def contributors(self) -> list[dict]:
        """Aggregate contributions per sender address, biggest first."""
        totals: dict[str, dict] = {}
        for c in self.contributions:
            key = c.get("from") or "unknown"
            entry = totals.setdefault(key, {"from": key, "amount": Decimal(0),
                                            "count": 0})
            entry["amount"] += Decimal(c["amount"])
            entry["count"] += 1
        out = sorted(totals.values(), key=lambda e: -e["amount"])
        for entry in out:
            entry["amount"] = fmt_amount(entry["amount"])
        return out

    def contribute_uri(self, amount=None) -> str:
        due = parse_amount(amount) if amount else (
            self.remaining if self.remaining > 0 else None)
        return sep7_pay_uri(self.receiver, due, self.memo,
                            self.asset_code, self.asset_issuer)

    def to_dict(self, base_url: str = "") -> dict:
        return {
            "id": self.id, "title": self.title, "receiver": self.receiver,
            "target": fmt_amount(self.target), "asset_code": self.asset_code,
            "asset_issuer": self.asset_issuer, "memo": self.memo,
            "created_at": self.created_at, "deadline": self.deadline,
            "deadline_label": fmt_deadline(self.deadline),
            "status": self.status(), "reached": self.reached,
            "collected": fmt_amount(self.collected),
            "remaining": fmt_amount(self.remaining),
            "progress": round(self.progress, 2),
            "contributions": self.contributions,
            "contributors": self.contributors(),
            "sep7_uri": self.contribute_uri(),
            "url": f"{base_url}/goal/{self.id}",
        }


def create_goal(store: Store, title: str, receiver: str, target,
                asset_code: str = "XLM", asset_issuer: str | None = None,
                deadline=None) -> Goal:
    if not (title or "").strip():
        raise ValueError("goal title is required")
    code, issuer = resolve_asset(asset_code, asset_issuer)
    ident = new_id()
    goal = Goal(id=ident, title=title.strip(),
                receiver=require_address(receiver, "receiver address"),
                target=fmt_amount(parse_amount(target)),
                memo=make_memo("goal", ident), created_at=int(time.time()),
                asset_code=code, asset_issuer=issuer,
                deadline=parse_deadline(deadline))
    store.put("goals", goal)
    return goal


def reconcile_goal(store: Store, goal: Goal,
                   horizon: str = HORIZON_TESTNET,
                   payments: list[dict] | None = None) -> bool:
    if payments is None:
        payments = fetch_payments(goal.receiver, horizon)
    candidates = [p for p in payments if p.get("memo") == goal.memo
                  and payment_matches_asset(p, goal.asset_code,
                                            goal.asset_issuer)]
    _, goal.contributions, changed = apply_payments(
        goal.contributions, "0", candidates)
    if changed:
        store.put("goals", goal)
    return changed


def goal_summary(goal: Goal, base_url: str = "") -> str:
    lines = [f"🎯 {goal.title} — {fmt_amount(goal.collected)}/"
             f"{fmt_amount(goal.target_dec)} {goal.asset_code} "
             f"({goal.progress:.0f}%)"]
    for c in goal.contributors():
        lines.append(f"• {c['from'][:6]}…{c['from'][-4:]}: "
                     f"{c['amount']} {goal.asset_code} ({c['count']}x)")
    if goal.deadline:
        lines.append(f"Deadline: {fmt_deadline(goal.deadline)}")
    lines.append(f"Contribute to {goal.receiver} with memo {goal.memo}")
    if base_url:
        lines.append(f"Details: {base_url}/goal/{goal.id}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Bulk payout planner
# --------------------------------------------------------------------------

@dataclass
class PayoutItem:
    name: str
    destination: str
    amount: str
    memo: str
    status: str = "pending"           # pending | partial | sent
    paid_amount: str = "0"
    tx_hash: str | None = None
    payments: list = field(default_factory=list)

    @property
    def amount_dec(self) -> Decimal:
        return Decimal(self.amount)

    @property
    def paid_dec(self) -> Decimal:
        return Decimal(self.paid_amount)

    @property
    def remaining(self) -> Decimal:
        return max(Decimal(0), self.amount_dec - self.paid_dec)

    def refresh_status(self) -> None:
        if self.paid_dec >= self.amount_dec:
            self.status = "sent"
        elif self.paid_dec > 0:
            self.status = "partial"
        else:
            self.status = "pending"


@dataclass
class Payout:
    id: str
    title: str
    sender: str                       # account the payouts come from
    created_at: int
    items: list                       # list[PayoutItem] (dicts after load)
    asset_code: str = "XLM"
    asset_issuer: str | None = None

    def __post_init__(self):
        self.items = [item if isinstance(item, PayoutItem)
                      else PayoutItem(**item) for item in self.items]

    @property
    def total(self) -> Decimal:
        return sum((i.amount_dec for i in self.items), Decimal(0))

    @property
    def sent_total(self) -> Decimal:
        return sum((min(i.paid_dec, i.amount_dec) for i in self.items),
                   Decimal(0))

    @property
    def progress(self) -> float:
        return float(self.sent_total / self.total * 100) if self.total else 0.0

    @property
    def done(self) -> bool:
        return all(i.status == "sent" for i in self.items)

    @property
    def fee_estimate_xlm(self) -> Decimal:
        """One payment op per recipient at the Stellar base fee, whether
        sent as one batched transaction or one tx each."""
        return Decimal(len(self.items) * BASE_FEE_STROOPS) * Decimal("0.0000001")

    def item_uri(self, item: PayoutItem) -> str:
        due = item.remaining if item.remaining > 0 else item.amount_dec
        return sep7_pay_uri(item.destination, due, item.memo,
                            self.asset_code, self.asset_issuer)

    def to_dict(self, base_url: str = "") -> dict:
        return {
            "id": self.id, "title": self.title, "sender": self.sender,
            "asset_code": self.asset_code, "asset_issuer": self.asset_issuer,
            "created_at": self.created_at,
            "total": fmt_amount(self.total),
            "sent_total": fmt_amount(self.sent_total),
            "progress": round(self.progress, 2), "done": self.done,
            "fee_estimate_xlm": fmt_amount(self.fee_estimate_xlm),
            "url": f"{base_url}/payout/{self.id}",
            "items": [{
                "name": i.name, "destination": i.destination,
                "amount": fmt_amount(i.amount_dec), "memo": i.memo,
                "status": i.status, "paid_amount": fmt_amount(i.paid_dec),
                "remaining": fmt_amount(i.remaining), "tx_hash": i.tx_hash,
                "payments": i.payments, "sep7_uri": self.item_uri(i),
            } for i in self.items],
        }


def parse_payout_items(spec) -> list[dict]:
    """Accept 'Name, G..., 12.5' lines (one per line) or a list of dicts."""
    items = []
    if isinstance(spec, str):
        for line in spec.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.replace(";", ",").split(",")]
            if len(parts) != 3:
                raise ValueError(
                    f"payout line must be 'Name, G...address, amount': {line!r}")
            items.append({"name": parts[0], "destination": parts[1],
                          "amount": parts[2]})
    elif isinstance(spec, (list, tuple)):
        items = [dict(i) for i in spec]
    else:
        raise ValueError("payout items must be text lines or a list")
    if not items:
        raise ValueError("at least one payout recipient required")
    for item in items:
        if not str(item.get("name", "")).strip():
            raise ValueError("every payout recipient needs a name")
        item["name"] = str(item["name"]).strip()
        item["destination"] = require_address(item.get("destination", ""),
                                              "destination address")
        item["amount"] = fmt_amount(parse_amount(item.get("amount")))
    return items


def create_payout(store: Store, title: str, sender: str, items,
                  asset_code: str = "XLM",
                  asset_issuer: str | None = None) -> Payout:
    if not (title or "").strip():
        raise ValueError("payout title is required")
    code, issuer = resolve_asset(asset_code, asset_issuer)
    ident = new_id()
    parsed = parse_payout_items(items)
    payout = Payout(
        id=ident, title=title.strip(),
        sender=require_address(sender, "sender address"),
        created_at=int(time.time()),
        items=[PayoutItem(name=i["name"], destination=i["destination"],
                          amount=i["amount"],
                          memo=make_memo("po", ident, n))
               for n, i in enumerate(parsed)],
        asset_code=code, asset_issuer=issuer)
    store.put("payouts", payout)
    return payout


def reconcile_payout(store: Store, payout: Payout,
                     horizon: str = HORIZON_TESTNET,
                     payments: list[dict] | None = None) -> list[PayoutItem]:
    """Mark items sent when a payment FROM the sender TO the recipient
    with the item memo lands on Horizon."""
    if payments is None:
        payments = fetch_account_payments(payout.sender, horizon)
    changed = []
    for item in payout.items:
        candidates = [p for p in payments
                      if p.get("memo") == item.memo
                      and p.get("from") == payout.sender
                      and p.get("to") == item.destination
                      and payment_matches_asset(p, payout.asset_code,
                                                payout.asset_issuer)]
        if not candidates:
            continue
        item.paid_amount, item.payments, did_change = apply_payments(
            item.payments, item.paid_amount, candidates)
        if did_change:
            item.tx_hash = item.payments[-1]["tx_hash"]
            item.refresh_status()
            changed.append(item)
    if changed:
        store.put("payouts", payout)
    return changed


def payout_csv(payout: Payout) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["payout_id", "title", "sender", "asset_code",
                     "asset_issuer", "name", "destination", "amount",
                     "paid_amount", "status", "memo", "tx_hash", "sep7_uri"])
    for i in payout.items:
        writer.writerow([payout.id, payout.title, payout.sender,
                         payout.asset_code, payout.asset_issuer or "", i.name,
                         i.destination, fmt_amount(i.amount_dec),
                         fmt_amount(i.paid_dec), i.status, i.memo,
                         i.tx_hash or "", payout.item_uri(i)])
    return buf.getvalue()


# --------------------------------------------------------------------------
# Escrow via Stellar claimable balances
# --------------------------------------------------------------------------

@dataclass
class Escrow:
    """A recorded claimable-balance escrow. OrbitSplit tracks the terms;
    the funds themselves sit on-chain, locked by time predicates:
    the claimant can claim after ``unlock_at``; the sender can reclaim
    after ``reclaim_at`` if it was never claimed."""
    id: str
    title: str
    sender: str
    claimant: str
    amount: str
    created_at: int
    unlock_at: int
    asset_code: str = "XLM"
    asset_issuer: str | None = None
    reclaim_at: int | None = None
    balance_id: str | None = None
    create_tx: str | None = None
    claim_tx: str | None = None
    state: str = "planned"            # planned | locked | claimed

    @property
    def amount_dec(self) -> Decimal:
        return Decimal(self.amount)

    def status(self, now: int | None = None) -> str:
        now = now or int(time.time())
        if self.state == "claimed":
            return "claimed"
        if self.state == "locked" and now >= self.unlock_at:
            return "claimable"
        return self.state

    def terms(self) -> str:
        text = (f"{fmt_amount(self.amount_dec)} {self.asset_code} locked for "
                f"{self.claimant[:6]}…{self.claimant[-4:]}, claimable after "
                f"{fmt_deadline(self.unlock_at)}")
        if self.reclaim_at:
            text += (f"; sender can reclaim after "
                     f"{fmt_deadline(self.reclaim_at)} if unclaimed")
        return text + "."

    def to_dict(self, base_url: str = "") -> dict:
        return {
            "id": self.id, "title": self.title, "sender": self.sender,
            "claimant": self.claimant, "amount": fmt_amount(self.amount_dec),
            "asset_code": self.asset_code, "asset_issuer": self.asset_issuer,
            "created_at": self.created_at, "unlock_at": self.unlock_at,
            "unlock_label": fmt_deadline(self.unlock_at),
            "reclaim_at": self.reclaim_at,
            "reclaim_label": fmt_deadline(self.reclaim_at),
            "balance_id": self.balance_id, "create_tx": self.create_tx,
            "claim_tx": self.claim_tx, "status": self.status(),
            "terms": self.terms(), "url": f"{base_url}/escrow",
        }


def create_escrow_record(store: Store, title: str, sender: str,
                         claimant: str, amount, unlock_at,
                         asset_code: str = "XLM",
                         asset_issuer: str | None = None,
                         reclaim_at=None) -> Escrow:
    if not (title or "").strip():
        raise ValueError("escrow title is required")
    code, issuer = resolve_asset(asset_code, asset_issuer)
    unlock = parse_deadline(unlock_at)
    if unlock is None:
        raise ValueError("unlock time is required")
    reclaim = parse_deadline(reclaim_at)
    if reclaim is not None and reclaim <= unlock:
        raise ValueError("reclaim time must be after the unlock time")
    escrow = Escrow(
        id=new_id(), title=title.strip(),
        sender=require_address(sender, "sender address"),
        claimant=require_address(claimant, "claimant address"),
        amount=fmt_amount(parse_amount(amount)),
        created_at=int(time.time()), unlock_at=unlock,
        asset_code=code, asset_issuer=issuer, reclaim_at=reclaim)
    store.put("escrows", escrow)
    return escrow


def build_claimants(claimant: str, unlock_at: int,
                    sender: str | None = None,
                    reclaim_at: int | None = None):
    """stellar-sdk Claimant list encoding the escrow terms as predicates:
    claimant = NOT(before unlock_at); sender reclaim = NOT(before
    reclaim_at). Imported lazily so the web app stays stdlib-only."""
    from stellar_sdk import ClaimPredicate, Claimant

    claimants = [Claimant(
        destination=claimant,
        predicate=ClaimPredicate.predicate_not(
            ClaimPredicate.predicate_before_absolute_time(int(unlock_at))))]
    if sender and reclaim_at:
        claimants.append(Claimant(
            destination=sender,
            predicate=ClaimPredicate.predicate_not(
                ClaimPredicate.predicate_before_absolute_time(int(reclaim_at)))))
    return claimants
