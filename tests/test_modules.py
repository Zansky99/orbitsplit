import time
from decimal import Decimal

import pytest

from modules import (Goal, Invoice, Payout, build_claimants,
                     create_escrow_record, create_goal, create_invoice,
                     create_payout, invoice_reminder, payout_csv,
                     reconcile_goal, reconcile_invoice, reconcile_payout)
from orbitsplit import Store

RECEIVER = "GC6APNFB2XS2SRHNVS7WEBB4WHOYITH4IX2RH6GGKIMK2OREWQMGM5LE"
ALICE = "GBHP5I7AK52FBPWURUXTC2XHXSM2HZALSQIVVMNM6MDHLNPBLTXCZFNW"
BOB = "GA3JEWHYKSRU5XKW6GZR2LH5LNDQ5SNJCFPGL3GIJNWQB4CXJAGF2CMH"


def payment(memo, amount, tx="tx1", frm=ALICE, to=RECEIVER,
            when="2026-12-23T00:00:00Z"):
    return {"amount": amount, "asset": "native", "asset_code": None,
            "asset_issuer": None, "from": frm, "to": to, "memo": memo,
            "memo_type": "text", "tx_hash": tx, "created_at": when}


# -- invoices ------------------------------------------------------------

def test_invoice_lifecycle(tmp_path):
    store = Store(tmp_path / "t.db")
    inv = create_invoice(store, "Northwind Studio", "Logo design", RECEIVER, "150",
                         due_date=int(time.time()) - 86400)
    assert inv.status() == "draft"          # overdue only once sent
    assert invoice_reminder(inv) is None
    inv.state = "sent"
    store.put("invoices", inv)
    assert inv.status() == "overdue"
    assert "overdue" in invoice_reminder(inv)

    assert reconcile_invoice(store, inv, payments=[
        payment(inv.memo, "50.0000000", tx="inv-1")])
    assert inv.status() == "overdue"        # still short past due date
    assert inv.remaining == Decimal("100")

    reconcile_invoice(store, inv, payments=[
        payment(inv.memo, "100.0000000", tx="inv-2")])
    assert inv.status() == "paid"
    assert inv.progress == 100.0
    assert invoice_reminder(inv) is None
    loaded = store.fetch("invoices", inv.id, Invoice)
    assert loaded.status() == "paid" and len(loaded.payments) == 2
    assert "memo=" + inv.memo in inv.pay_uri()


# -- goals ---------------------------------------------------------------

def test_goal_contributions_aggregate_and_dedupe(tmp_path):
    store = Store(tmp_path / "t.db")
    goal = create_goal(store, "Group trip fund", RECEIVER, "500")
    payments = [
        payment(goal.memo, "100.0000000", tx="g1", frm=ALICE),
        payment(goal.memo, "50.0000000", tx="g2", frm=ALICE,
                when="2026-12-23T01:00:00Z"),
        payment(goal.memo, "200.0000000", tx="g3", frm=BOB,
                when="2026-12-23T02:00:00Z"),
        payment("goal-other", "999.0000000", tx="g4", frm=BOB),
    ]
    assert reconcile_goal(store, goal, payments=payments)
    assert goal.collected == Decimal("350")
    assert goal.progress == 70.0
    assert goal.status() == "collecting"
    contributors = goal.contributors()
    assert contributors[0] == {"from": BOB, "amount": "200", "count": 1}
    assert contributors[1] == {"from": ALICE, "amount": "150", "count": 2}
    # Re-running with the same Horizon page changes nothing.
    assert not reconcile_goal(store, goal, payments=payments)
    assert goal.collected == Decimal("350")
    reconcile_goal(store, goal, payments=[
        payment(goal.memo, "150.0000000", tx="g5", frm=BOB,
                when="2026-12-23T03:00:00Z")])
    assert goal.reached and goal.status() == "reached"
    assert store.fetch("goals", goal.id, Goal).reached


# -- payouts -------------------------------------------------------------

def test_payout_plan_and_reconcile(tmp_path):
    store = Store(tmp_path / "t.db")
    payout = create_payout(store, "Contributor payouts", RECEIVER,
                           f"Ava, {ALICE}, 25\nMateo, {BOB}, 25")
    assert payout.total == Decimal("50")
    assert payout.fee_estimate_xlm == Decimal("0.00002")  # 2 ops x base fee
    ava, mateo = payout.items
    assert ava.memo != mateo.memo
    assert f"destination={ALICE}" in payout.item_uri(ava)

    changed = reconcile_payout(store, payout, payments=[
        # right memo but from the wrong sender -> must not count
        payment(ava.memo, "25.0000000", tx="po-x", frm=BOB, to=ALICE),
        payment(ava.memo, "25.0000000", tx="po-1", frm=RECEIVER, to=ALICE),
        payment(mateo.memo, "10.0000000", tx="po-2", frm=RECEIVER, to=BOB),
    ])
    assert [i.name for i in changed] == ["Ava", "Mateo"]
    assert ava.status == "sent" and ava.tx_hash == "po-1"
    assert mateo.status == "partial" and mateo.remaining == Decimal("15")
    assert payout.progress == 70.0
    assert "Ava" in payout_csv(payout)
    loaded = store.fetch("payouts", payout.id, Payout)
    assert loaded.items[0].status == "sent"


def test_payout_rejects_bad_lines(tmp_path):
    store = Store(tmp_path / "t.db")
    with pytest.raises(ValueError, match="payout line"):
        create_payout(store, "x", RECEIVER, "just a name")
    with pytest.raises(ValueError, match="invalid Stellar"):
        create_payout(store, "x", RECEIVER, "Ava, GNOPE, 10")


# -- escrow --------------------------------------------------------------

def test_escrow_record_and_claimant_predicates(tmp_path):
    store = Store(tmp_path / "t.db")
    unlock = int(time.time()) + 3600
    reclaim = unlock + 7 * 86400
    escrow = create_escrow_record(store, "Camera deposit", RECEIVER, ALICE,
                                  "50", unlock, reclaim_at=reclaim)
    assert escrow.status() == "planned"
    assert "claimable after" in escrow.terms()
    escrow.state = "locked"
    assert escrow.status(now=unlock - 1) == "locked"
    assert escrow.status(now=unlock + 1) == "claimable"

    claimants = build_claimants(ALICE, unlock, sender=RECEIVER,
                                reclaim_at=reclaim)
    assert [c.destination for c in claimants] == [ALICE, RECEIVER]
    # Predicate is NOT(before unlock): claimable only after the time.
    predicate = claimants[0].predicate.to_xdr_object()
    assert predicate.type.value == 3  # CLAIM_PREDICATE_NOT
    assert predicate.not_predicate.abs_before.int64 == unlock

    with pytest.raises(ValueError, match="reclaim time"):
        create_escrow_record(store, "bad", RECEIVER, ALICE, "5",
                             unlock, reclaim_at=unlock - 1)
