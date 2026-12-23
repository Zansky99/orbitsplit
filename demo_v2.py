"""OrbitSplit v2 end-to-end testnet proof.

Funds throwaway Friendbot accounts and exercises every module for real
on Stellar testnet:

1. Weighted split bill (Asel:2, Bima:1, Citra:1) with a PARTIAL payment
   that the agent sums with the follow-up payment.
2. Multi-asset bill in USDC. Testnet USDC from Circle needs their
   faucet, so the demo issues a throwaway test asset with code USDC —
   the asset code + issuer matching path is identical, and the app
   defaults to Circle's testnet issuer for real use.
3. Invoice paid by the client, marked paid by the agent.
4. Savings goal / arisan with two contributors.
5. Bulk payout plan, one item paid and detected, one still pending.
6. Escrow: a real claimable balance locked with a time predicate,
   then claimed after the unlock time.

Writes the evidence (public keys + tx hashes only) to docs/demo-v2.json.
Uses ONLY freshly generated testnet keypairs. Never put a real secret here.
Run: python demo_v2.py
"""
import json
import time
from decimal import Decimal
from pathlib import Path

import requests
from stellar_sdk import Asset, Keypair, Network, Server, TransactionBuilder

from modules import (build_claimants, create_escrow_record, create_goal,
                     create_invoice, create_payout, reconcile_goal,
                     reconcile_invoice, reconcile_payout)
from orbitsplit import Store, create_bill, reconcile

HORIZON = "https://horizon-testnet.stellar.org"
server = Server(HORIZON)
evidence: dict = {"network": "stellar-testnet", "modules": {}}


def fund(kp: Keypair) -> None:
    for attempt in range(3):
        r = requests.get(f"https://friendbot.stellar.org?addr={kp.public_key}",
                         timeout=60)
        if r.ok:
            return
        time.sleep(3 * (attempt + 1))
    r.raise_for_status()


def submit(sender: Keypair, build) -> str:
    """Build fresh (new sequence) and submit, retrying transient errors."""
    last = None
    for attempt in range(3):
        try:
            account = server.load_account(sender.public_key)
            tx = build(TransactionBuilder(
                account, Network.TESTNET_NETWORK_PASSPHRASE, base_fee=100))
            tx = tx.set_timeout(120).build()
            tx.sign(sender)
            return server.submit_transaction(tx)["hash"]
        except Exception as exc:  # noqa: BLE001 - demo retry
            last = exc
            time.sleep(3 * (attempt + 1))
    raise last


def pay(sender: Keypair, dest: str, amount, memo: str,
        asset: Asset | None = None) -> str:
    return submit(sender, lambda b: b.append_payment_op(
        dest, asset or Asset.native(), str(amount)).add_text_memo(memo))


def main() -> None:
    receiver, asel, bima, citra, issuer = (Keypair.random() for _ in range(5))
    people = {"Asel": asel, "Bima": bima, "Citra": citra}
    print("receiver:", receiver.public_key)
    for kp in (receiver, asel, bima, citra, issuer):
        fund(kp)
    print("friendbot funded 5 testnet accounts")
    evidence["receiver"] = receiver.public_key

    store = Store("demo_v2.db")

    # 1) Weighted split + partial payments ------------------------------
    bill = create_bill(store, "Team dinner — weighted split",
                       receiver.public_key, Decimal("40"),
                       "Asel:2, Bima:1, Citra:1",
                       deadline=int(time.time()) + 2 * 86400)
    shares = {s.name: s for s in bill.shares}
    print(f"\n[split] bill {bill.id}: " +
          ", ".join(f"{s.name}={s.amount} XLM ({s.memo})" for s in bill.shares))
    h1 = pay(asel, receiver.public_key, "8", shares["Asel"].memo)
    reconcile(store, bill)
    print(f"[split] Asel paid 8/20 partial, tx {h1} -> "
          f"status={shares['Asel'].status}")
    h2 = pay(asel, receiver.public_key, "12", shares["Asel"].memo)
    h3 = pay(bima, receiver.public_key, "10", shares["Bima"].memo)
    reconcile(store, bill)
    print(f"[split] Asel topped up 12 (tx {h2}), Bima paid 10 (tx {h3})")
    print(f"[split] progress {bill.progress:.0f}%, " +
          ", ".join(f"{s.name}={s.status}" for s in bill.shares))
    evidence["modules"]["weighted_split_partial"] = {
        "bill_id": bill.id, "total": "40 XLM", "split": "Asel:2 Bima:1 Citra:1",
        "asel_partial_tx": h1, "asel_topup_tx": h2, "bima_tx": h3,
        "progress": bill.progress,
        "statuses": {s.name: s.status for s in bill.shares}}

    # 2) Multi-asset: USDC bill -----------------------------------------
    usdc = Asset("USDC", issuer.public_key)
    trust_txs = [submit(kp, lambda b: b.append_change_trust_op(usdc))
                 for kp in (receiver, citra)]
    fund_tx = pay(issuer, citra.public_key, "20", "demo-usdc-fund", usdc)
    usdc_bill = create_bill(store, "Design tools — USDC split",
                            receiver.public_key, Decimal("12"),
                            "Citra:1, Bima:1", asset_code="USDC",
                            asset_issuer=issuer.public_key)
    citra_share = usdc_bill.shares[0]
    h_usdc = pay(citra, receiver.public_key, "6", citra_share.memo, usdc)
    reconcile(store, usdc_bill)
    print(f"\n[usdc] demo issuer {issuer.public_key}")
    print(f"[usdc] Citra paid 6 USDC, tx {h_usdc} -> "
          f"status={citra_share.status}, progress {usdc_bill.progress:.0f}%")
    evidence["modules"]["multi_asset_usdc"] = {
        "bill_id": usdc_bill.id, "asset": "USDC",
        "demo_issuer": issuer.public_key,
        "note": "throwaway test issuer; app defaults to Circle testnet issuer",
        "trustline_txs": trust_txs, "funding_tx": fund_tx,
        "citra_payment_tx": h_usdc, "progress": usdc_bill.progress}

    # 3) Invoice ---------------------------------------------------------
    invoice = create_invoice(store, "Bima (client)", "Logo design — OrbitSplit demo",
                             receiver.public_key, "15",
                             due_date=int(time.time()) + 7 * 86400, send=True)
    h_inv = pay(bima, receiver.public_key, "15", invoice.memo)
    reconcile_invoice(store, invoice)
    print(f"\n[invoice] {invoice.id} memo {invoice.memo}: Bima paid 15 XLM, "
          f"tx {h_inv} -> status={invoice.status()}")
    evidence["modules"]["invoice"] = {
        "invoice_id": invoice.id, "amount": "15 XLM", "payment_tx": h_inv,
        "status": invoice.status()}

    # 4) Savings goal / arisan ------------------------------------------
    goal = create_goal(store, "Arisan — OrbitSplit demo", receiver.public_key,
                       "50", deadline=int(time.time()) + 14 * 86400)
    h_g1 = pay(asel, receiver.public_key, "20", goal.memo)
    h_g2 = pay(bima, receiver.public_key, "15", goal.memo)
    reconcile_goal(store, goal)
    print(f"\n[goal] {goal.id} memo {goal.memo}: Asel 20 (tx {h_g1}), "
          f"Bima 15 (tx {h_g2}) -> {goal.collected}/50 XLM "
          f"({goal.progress:.0f}%), contributors={len(goal.contributors())}")
    evidence["modules"]["savings_goal"] = {
        "goal_id": goal.id, "target": "50 XLM",
        "contribution_txs": [h_g1, h_g2],
        "collected": str(goal.collected), "progress": goal.progress}

    # 5) Bulk payout ------------------------------------------------------
    payout = create_payout(
        store, "Contributor payouts — demo", receiver.public_key,
        f"Citra, {citra.public_key}, 5\nAsel, {asel.public_key}, 5")
    h_po = pay(receiver, citra.public_key, "5", payout.items[0].memo)
    reconcile_payout(store, payout)
    print(f"\n[payout] {payout.id}: paid Citra 5 XLM, tx {h_po} -> " +
          ", ".join(f"{i.name}={i.status}" for i in payout.items) +
          f", fee estimate {payout.fee_estimate_xlm} XLM")
    evidence["modules"]["bulk_payout"] = {
        "payout_id": payout.id, "total": "10 XLM",
        "fee_estimate_xlm": str(payout.fee_estimate_xlm),
        "citra_payment_tx": h_po,
        "statuses": {i.name: i.status for i in payout.items}}

    # 6) Escrow via claimable balance ------------------------------------
    unlock_at = int(time.time()) + 25
    reclaim_at = unlock_at + 3600
    escrow = create_escrow_record(store, "Escrow demo — claimable balance",
                                  asel.public_key, bima.public_key, "7",
                                  unlock_at, reclaim_at=reclaim_at)
    claimants = build_claimants(bima.public_key, unlock_at,
                                sender=asel.public_key,
                                reclaim_at=reclaim_at)
    h_lock = submit(asel, lambda b: b.append_create_claimable_balance_op(
        Asset.native(), "7", claimants))
    balances = requests.get(
        f"{HORIZON}/claimable_balances?claimant={bima.public_key}",
        timeout=30).json()["_embedded"]["records"]
    balance_id = balances[0]["id"]
    escrow.state = "locked"
    escrow.balance_id = balance_id
    escrow.create_tx = h_lock
    store.put("escrows", escrow)
    print(f"\n[escrow] locked 7 XLM for Bima, tx {h_lock}")
    print(f"[escrow] balance_id {balance_id}, claimable after {unlock_at}")
    wait = max(0, unlock_at - int(time.time())) + 3
    print(f"[escrow] waiting {wait}s for the time predicate...")
    time.sleep(wait)
    h_claim = submit(bima, lambda b: b.append_claim_claimable_balance_op(
        balance_id))
    escrow.state = "claimed"
    escrow.claim_tx = h_claim
    store.put("escrows", escrow)
    print(f"[escrow] Bima claimed after unlock, tx {h_claim}")
    evidence["modules"]["escrow_claimable_balance"] = {
        "escrow_id": escrow.id, "amount": "7 XLM",
        "sender": asel.public_key, "claimant": bima.public_key,
        "unlock_at": unlock_at, "reclaim_at": reclaim_at,
        "balance_id": balance_id, "lock_tx": h_lock, "claim_tx": h_claim}

    evidence["explorer"] = ("https://stellar.expert/explorer/testnet/account/"
                            + receiver.public_key)
    Path("docs").mkdir(exist_ok=True)
    Path("docs/demo-v2.json").write_text(json.dumps(evidence, indent=2))
    print("\nevidence written to docs/demo-v2.json")
    print("verify:", evidence["explorer"])


if __name__ == "__main__":
    main()
