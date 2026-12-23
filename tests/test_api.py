import json
import threading
import urllib.error
import urllib.request

import pytest

from app import create_server
from orbitsplit import Store

RECEIVER = "GC6APNFB2XS2SRHNVS7WEBB4WHOYITH4IX2RH6GGKIMK2OREWQMGM5LE"
ALICE = "GBHP5I7AK52FBPWURUXTC2XHXSM2HZALSQIVVMNM6MDHLNPBLTXCZFNW"


@pytest.fixture()
def base(tmp_path):
    server = create_server("127.0.0.1", 0, Store(tmp_path / "api.db"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def request(base, path, payload=None, form=None):
    if payload is not None:
        data, ctype = json.dumps(payload).encode(), "application/json"
    elif form is not None:
        from urllib.parse import urlencode
        data, ctype = urlencode(form).encode(), \
            "application/x-www-form-urlencoded"
    else:
        data, ctype = None, None
    req = urllib.request.Request(base + path, data=data, method=
                                 "POST" if data is not None else "GET")
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers.get_content_type(), \
                resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get_content_type(), exc.read().decode()


def test_bill_api_weighted_usdc_roundtrip(base):
    status, _, body = request(base, "/api/bills", {
        "title": "Team lunch", "receiver": RECEIVER, "total": "12",
        "asset_code": "USDC", "deadline": "2026-12-30",
        "participants": [{"name": "Ava", "weight": 2},
                         {"name": "Mateo", "weight": 1},
                         {"name": "Yuki", "weight": 1}]})
    assert status == 201
    bill = json.loads(body)
    assert [s["amount"] for s in bill["shares"]] == ["6", "3", "3"]
    assert bill["asset_issuer"].startswith("GBBD47")
    assert "asset_code=USDC" in bill["shares"][0]["sep7_uri"]

    status, _, body = request(base, "/api/bills")
    assert status == 200 and len(json.loads(body)) == 1
    status, _, body = request(base, f"/api/bills/{bill['id']}")
    assert json.loads(body)["title"] == "Team lunch"
    status, _, _ = request(base, "/api/bills/nope")
    assert status == 404

    # Reconcile against testnet Horizon: receiver has no such payments,
    # so nothing changes but the call succeeds.
    status, _, body = request(base, f"/api/bills/{bill['id']}/reconcile", {})
    assert status == 200
    assert json.loads(body)["changed"] == []


def test_api_validation_errors(base):
    status, _, body = request(base, "/api/bills", {
        "title": "x", "receiver": "GNOPE", "total": "10",
        "participants": ["a"]})
    assert status == 400 and "invalid Stellar" in json.loads(body)["error"]
    status, _, body = request(base, "/api/bills", {"title": "x"})
    assert status == 400 and "missing field" in json.loads(body)["error"]


def test_module_apis_and_stats(base):
    status, _, body = request(base, "/api/invoices", {
        "client": "Northwind Studio", "description": "Design", "receiver": RECEIVER,
        "amount": "150", "send": True})
    assert status == 201
    assert json.loads(body)["status"] == "sent"

    status, _, body = request(base, "/api/goals", {
        "title": "Group trip fund", "receiver": RECEIVER, "target": "500"})
    assert status == 201 and json.loads(body)["status"] == "open"

    status, _, body = request(base, "/api/payouts", {
        "title": "Payouts", "sender": RECEIVER,
        "items": [{"name": "Ava", "destination": ALICE, "amount": "25"}]})
    assert status == 201
    assert json.loads(body)["fee_estimate_xlm"] == "0.00001"

    status, _, body = request(base, "/api/stats")
    stats = json.loads(body)
    assert stats["invoices"] == 1 and stats["goals"] == 1
    assert stats["payout_items"] == 1


def test_pages_and_csv(base):
    _, _, body = request(base, "/api/bills", {
        "title": "Dinner", "receiver": RECEIVER, "total": "40",
        "participants": "Ava:2, Mateo:1, Yuki:1"})
    bill_id = json.loads(body)["id"]
    for path, needle in [("/", "Group payments"),
                         ("/split", "Weighted"),
                         (f"/bill/{bill_id}", "Group-chat summary"),
                         ("/invoices", "Invoices"), ("/goals", "Savings goals"),
                         ("/payouts", "Bulk payouts"),
                         ("/escrow", "claimable balances")]:
        status, ctype, body = request(base, path)
        assert status == 200 and needle in body, path
    status, ctype, body = request(base, f"/bill/{bill_id}.csv")
    assert status == 200 and ctype == "text/csv"
    assert "Ava,2,20" in body


def test_web_form_create_bill(base):
    status, _, body = request(base, "/create", form={
        "title": "Rent + utilities", "receiver": RECEIVER, "total": "30",
        "names": "Ava, Mateo, Yuki", "asset_code": "XLM",
        "asset_issuer": "", "deadline": "", "note": ""})
    assert status == 200  # redirect followed to the public bill page
    assert "Rent + utilities" in body and "10 XLM" in body


def test_global_asset_code_with_issuer(base):
    # EURC (or any non-preset Stellar asset) works by code + issuer.
    status, _, body = request(base, "/api/bills", {
        "title": "Rent + utilities — Toronto roommates",
        "receiver": RECEIVER, "total": "90", "asset_code": "EURC",
        "asset_issuer": ALICE, "participants": ["Ava", "Mateo", "Yuki"]})
    assert status == 201
    bill = json.loads(body)
    assert bill["asset_code"] == "EURC" and bill["asset_issuer"] == ALICE
    assert "asset_code=EURC" in bill["shares"][0]["sep7_uri"]
    _, _, page = request(base, "/split")
    assert "EURC" in page and "any Stellar asset" in page
