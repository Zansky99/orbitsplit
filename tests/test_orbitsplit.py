from decimal import Decimal

from orbitsplit import (Store, create_bill, make_memo, reconcile,
                        sep7_pay_uri, split_amount)


def test_split_sums_exactly():
    shares = split_amount(Decimal("10"), ["a", "b", "c"])
    assert sum(a for _, a in shares) == Decimal("10")
    assert shares[0][1] > shares[1][1]  # remainder to first


def test_memo_fits_28_bytes():
    assert len(make_memo("deadbeef", 12).encode()) <= 28


def test_sep7_uri():
    uri = sep7_pay_uri("GABC", Decimal("10.5"), "os-x-0")
    assert uri.startswith("web+stellar:pay?")
    assert "destination=GABC" in uri and "amount=10.5" in uri
    assert "memo_type=MEMO_TEXT" in uri


def test_reconcile_matches_memo_and_amount(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    bill = create_bill(store, "t", "GRECEIVER", Decimal("30"), ["a", "b"])
    fake = [
        {"amount": "15.0000000", "asset": "native", "from": "GA",
         "memo": bill.shares[0].memo, "memo_type": "text",
         "tx_hash": "hash-a", "created_at": "2026-12-23T00:00:00Z"},
        # right memo, short amount -> must NOT count
        {"amount": "1.0000000", "asset": "native", "from": "GB",
         "memo": bill.shares[1].memo, "memo_type": "text",
         "tx_hash": "hash-b", "created_at": "2026-12-23T00:00:00Z"},
    ]
    monkeypatch.setattr("orbitsplit.fetch_payments", lambda r, h=None: fake)
    newly = reconcile(store, bill)
    assert [s.name for s in newly] == ["a"]
    assert bill.shares[0].tx_hash == "hash-a"
    assert bill.progress == 50.0 and not bill.settled
