import time
from decimal import Decimal

import pytest

from orbitsplit import (USDC_TESTNET_ISSUER, Store, bill_csv, create_bill,
                        is_valid_stellar_address, make_memo, parse_participants,
                        reconcile, reminder_lines, sep7_pay_uri, split_amount,
                        split_participants, summary_text)

RECEIVER = "GC6APNFB2XS2SRHNVS7WEBB4WHOYITH4IX2RH6GGKIMK2OREWQMGM5LE"
PAYER = "GBHP5I7AK52FBPWURUXTC2XHXSM2HZALSQIVVMNM6MDHLNPBLTXCZFNW"


def payment(memo, amount, tx="tx1", asset="native", code=None, issuer=None,
            frm=PAYER, when="2026-12-23T00:00:00Z"):
    return {"amount": amount, "asset": asset, "asset_code": code,
            "asset_issuer": issuer, "from": frm, "to": RECEIVER,
            "memo": memo, "memo_type": "text", "tx_hash": tx,
            "created_at": when}


# -- splitting -----------------------------------------------------------

def test_split_sums_exactly():
    shares = split_amount(Decimal("10"), ["a", "b", "c"])
    assert sum(a for _, a in shares) == Decimal("10")
    assert shares[0][1] > shares[1][1]  # remainder to first on ties


def test_weighted_split():
    parts = parse_participants("Asel:2, Bima:1, Citra:1")
    shares = split_participants(Decimal("40"), parts)
    assert [(n, str(a)) for n, a, _ in shares] == [
        ("Asel", "20.0000000"), ("Bima", "10.0000000"), ("Citra", "10.0000000")]


def test_weighted_split_stroop_exact_with_awkward_total():
    parts = parse_participants("a:1, b:1, c:1")
    shares = split_participants(Decimal("0.0000010"), parts)  # 10 stroops
    assert sum(a for _, a, _ in shares) == Decimal("0.0000010")
    assert sorted(a for _, a, _ in shares) == [
        Decimal("0.0000003"), Decimal("0.0000003"), Decimal("0.0000004")]


def test_explicit_split():
    parts = parse_participants("Asel=12.5, Bima=7.5")
    shares = split_participants(Decimal("20"), parts)
    assert [a for _, a, _ in shares] == [Decimal("12.5"), Decimal("7.5")]


def test_mixed_explicit_and_weighted():
    parts = parse_participants("Asel=10, Bima:1, Citra:2")
    shares = split_participants(Decimal("40"), parts)
    assert [a for _, a, _ in shares] == [
        Decimal("10"), Decimal("10.0000000"), Decimal("20.0000000")]


def test_explicit_sum_mismatch_rejected():
    with pytest.raises(ValueError, match="explicit shares sum"):
        split_participants(Decimal("20"), parse_participants("a=5, b=5"))
    with pytest.raises(ValueError, match="more than the total"):
        split_participants(Decimal("20"), parse_participants("a=25, b:1"))


def test_participants_from_api_dicts():
    parts = parse_participants([{"name": "a", "weight": 3},
                                {"name": "b", "amount": "5"}])
    shares = split_participants(Decimal("20"), parts)
    assert [a for _, a, _ in shares] == [Decimal("15.0000000"), Decimal("5")]


# -- primitives ----------------------------------------------------------

def test_memo_fits_28_bytes():
    assert len(make_memo("os", "deadbeef", 12).encode()) <= 28
    assert len(make_memo("goal", "deadbeef").encode()) <= 28


def test_sep7_uri_xlm_and_usdc():
    uri = sep7_pay_uri(RECEIVER, Decimal("10.5"), "os-x-0")
    assert uri.startswith("web+stellar:pay?")
    assert f"destination={RECEIVER}" in uri and "amount=10.5" in uri
    assert "asset_code" not in uri
    usdc = sep7_pay_uri(RECEIVER, Decimal("6"), "os-x-1", "USDC",
                        USDC_TESTNET_ISSUER)
    assert "asset_code=USDC" in usdc
    assert f"asset_issuer={USDC_TESTNET_ISSUER}" in usdc


def test_address_validation():
    assert is_valid_stellar_address(RECEIVER)
    assert not is_valid_stellar_address(RECEIVER[:-1] + "A")  # bad checksum
    assert not is_valid_stellar_address("GRECEIVER")
    assert not is_valid_stellar_address("")


def test_create_bill_rejects_bad_receiver(tmp_path):
    with pytest.raises(ValueError, match="invalid Stellar"):
        create_bill(Store(tmp_path / "t.db"), "t", "GNOPE", Decimal("10"),
                    ["a"])


# -- reconciliation: partial, overpay, dedupe, assets --------------------

def test_partial_payments_sum_to_paid(tmp_path):
    store = Store(tmp_path / "t.db")
    bill = create_bill(store, "t", RECEIVER, Decimal("40"), "Asel:2, Bima:1, Citra:1")
    asel = bill.shares[0]
    changed = reconcile(store, bill, payments=[
        payment(asel.memo, "8.0000000", tx="tx-part-1")])
    assert [s.name for s in changed] == ["Asel"]
    assert asel.status == "partial"
    assert asel.remaining == Decimal("12")
    assert bill.progress == 20.0

    reconcile(store, bill, payments=[
        payment(asel.memo, "8.0000000", tx="tx-part-1"),  # duplicate: no double count
        payment(asel.memo, "12.0000000", tx="tx-part-2",
                when="2026-12-23T01:00:00Z")])
    assert asel.status == "paid"
    assert asel.paid_dec == Decimal("20")
    assert asel.paid_at == "2026-12-23T01:00:00Z"
    assert len(asel.payments) == 2


def test_overpay_is_recorded(tmp_path):
    store = Store(tmp_path / "t.db")
    bill = create_bill(store, "t", RECEIVER, Decimal("10"), ["a", "b"])
    reconcile(store, bill, payments=[
        payment(bill.shares[0].memo, "7.5000000", tx="tx-over")])
    share = bill.shares[0]
    assert share.status == "paid"
    assert share.overpaid == Decimal("2.5")
    assert bill.overpaid_total == Decimal("2.5")
    assert bill.progress == 75.0  # capped math uses actual collected


def test_wrong_asset_or_memo_does_not_count(tmp_path):
    store = Store(tmp_path / "t.db")
    bill = create_bill(store, "t", RECEIVER, Decimal("12"), ["a", "b"],
                       asset_code="USDC")
    assert bill.asset_issuer == USDC_TESTNET_ISSUER  # default Circle issuer
    memo = bill.shares[0].memo
    reconcile(store, bill, payments=[
        payment(memo, "6.0000000", tx="tx-xlm"),  # XLM into a USDC bill
        payment(memo, "6.0000000", tx="tx-fake-usdc",
                asset="credit_alphanum4", code="USDC", issuer=PAYER),
        payment("os-other-0", "6.0000000", tx="tx-wrong-memo",
                asset="credit_alphanum4", code="USDC",
                issuer=USDC_TESTNET_ISSUER),
    ])
    assert bill.shares[0].status == "pending"
    reconcile(store, bill, payments=[
        payment(memo, "6.0000000", tx="tx-real-usdc",
                asset="credit_alphanum4", code="USDC",
                issuer=USDC_TESTNET_ISSUER)])
    assert bill.shares[0].status == "paid"


def test_deadline_overdue_and_reminder_escalation(tmp_path):
    store = Store(tmp_path / "t.db")
    past = int(time.time()) - 3 * 86400
    bill = create_bill(store, "t", RECEIVER, Decimal("10"), ["a", "b"],
                       deadline=past)
    assert bill.is_overdue()
    assert bill.status_label() == "overdue"
    lines = reminder_lines(bill)
    assert all("OVERDUE" in line for line in lines)

    soon = create_bill(store, "t2", RECEIVER, Decimal("10"), ["a"],
                       deadline=int(time.time()) + 3600)
    assert "Due in" in reminder_lines(soon)[0]

    settled = create_bill(store, "t3", RECEIVER, Decimal("10"), ["a"],
                          deadline=past)
    reconcile(store, settled,
              payments=[payment(settled.shares[0].memo, "10.0000000")])
    assert settled.settled and not settled.is_overdue()
    assert reminder_lines(settled) == []


def test_summary_and_csv(tmp_path):
    store = Store(tmp_path / "t.db")
    bill = create_bill(store, "Dinner", RECEIVER, Decimal("40"),
                       "Asel:2, Bima:1, Citra:1")
    reconcile(store, bill, payments=[
        payment(bill.shares[0].memo, "20.0000000", tx="tx-a"),
        payment(bill.shares[1].memo, "4.0000000", tx="tx-b")])
    text = summary_text(bill, "http://example.test")
    assert "✅ Asel: 20 XLM paid" in text
    assert "still owes 6 XLM" in text
    assert "http://example.test/bill/" + bill.id in text
    csv_text = bill_csv(bill)
    assert csv_text.splitlines()[0].startswith("bill_id,title,asset_code")
    assert "Asel,2,20,20,0,0,paid" in csv_text


def test_store_roundtrip_and_old_format_migration(tmp_path):
    store = Store(tmp_path / "t.db")
    bill = create_bill(store, "t", RECEIVER, Decimal("10"), ["a", "b"],
                       asset_code="USDC", deadline="2026-12-30")
    loaded = store.get(bill.id)
    assert loaded.asset_code == "USDC" and loaded.deadline is not None
    assert loaded.to_dict()["shares"][0]["sep7_uri"].startswith("web+stellar:pay?")

    # A pre-v2 record (no paid_amount/payments/asset fields) still loads,
    # and its paid share keeps its receipt.
    import json
    old = {"id": "oldbill1", "title": "old", "receiver": RECEIVER,
           "total": "30", "created_at": 1,
           "shares": [{"name": "Asel", "amount": "10",
                       "memo": "os-oldbill1-0", "status": "paid",
                       "tx_hash": "cb64ed07", "paid_at": "2026-12-23T00:00:00Z"},
                      {"name": "Bima", "amount": "20",
                       "memo": "os-oldbill1-1", "status": "pending",
                       "tx_hash": None, "paid_at": None}]}
    store.db.execute("INSERT INTO bills VALUES (?, ?)",
                     ("oldbill1", json.dumps(old)))
    store.db.commit()
    migrated = store.get("oldbill1")
    assert migrated.shares[0].paid_dec == Decimal("10")
    assert migrated.shares[0].payments[0]["tx_hash"] == "cb64ed07"
    assert migrated.progress == pytest.approx(33.33, abs=0.01)
