# 🛰️ OrbitSplit — group payments on Stellar

**The problem.** Money between people is rarely one payment. It's a dinner
split three ways where one person pays half now, an invoice a client
settles late, an arisan everyone chips into, a payout run to twenty
contributors, a deposit held until a job is done. Payment apps solve the
transfer; nobody solves the *tracking* — so it lives in group-chat
screenshots and "who already paid?".

**OrbitSplit** is a group-payments hub on Stellar with one idea at its
core: **the ledger is the receipt**. Every obligation gets an exact
amount, a unique text memo, and a SEP-7 payment link/QR. Payers pay the
receiver **directly** from any Stellar wallet — no custodian, no escrow
contract for the core flow, OrbitSplit never touches funds or keys. A
reconciliation **agent** polls Horizon, matches payments by **asset +
memo**, sums partial payments, records overpayments, and marks
everything pending / partial / paid / overdue with transaction hashes as
public receipts.

Built for **Stellar Hacks: Full Orbit** (Dec 2026). Runs on **testnet**
today; the same code points at mainnet Horizon by changing one constant.

![OrbitSplit dashboard](docs/dashboard.png)

## Five modules, one agent

| Module | What it does | On-chain proof |
|---|---|---|
| 🧾 **Split bills** | Equal, **weighted** (`Asel:2, Bima:1, Citra:1`) or **explicit** (`Asel=20, Bima=10`) shares — stroop-exact, mixing allowed. Partial payments sum up, overpayments recorded, deadline + overdue status, shareable public page `/bill/<id>`, CSV export, copy-paste group summary. | ✅ testnet |
| 📄 **Invoices** | Client, amount, due date; draft → sent → partial → paid / overdue. Public invoice page with SEP-7 link + QR. | ✅ testnet |
| 🎯 **Savings goals & arisan** | One target, many contributors, one memo. Live progress, contributor leaderboard, deadline. | ✅ testnet |
| 💸 **Bulk payouts** | Recipient list → per-person SEP-7 links, CSV plan, fee estimate; items flip to *sent* as payments land on Horizon. | ✅ testnet |
| 🔐 **Escrow** | Funds locked in a Stellar **claimable balance** with time predicates: claimant claims after unlock, sender reclaims later if never claimed. Neither side trusts OrbitSplit. | ✅ testnet |

Cross-cutting: **XLM + USDC** (Circle testnet issuer by default, any
asset code + issuer supported) in SEP-7 URIs and reconciliation,
escalating agent reminders (friendly → due-soon → 🔥 overdue), a modern
responsive dashboard with combined statistics, and a **JSON API**.

![Public bill page with weighted shares, partial-payment receipts and QR codes](docs/bill-page.png)

## Verified on Stellar testnet

### v2 demo — every module, 23 Dec 2026

Receiver `GAGMTGMY7GCZJGR22PKEWZ5G5NFNECZEMGSYLX54IDBAQHZQZMNCVKS7`.
Full machine-readable evidence in [`docs/demo-v2.json`](docs/demo-v2.json);
reproduce with `python demo_v2.py` (throwaway Friendbot accounts only).

| Flow | Result | Transaction(s) |
|---|---|---|
| Weighted split 40 XLM (`Asel:2, Bima:1, Citra:1` → 20/10/10) | Asel paid **8 partial**, agent showed `partial`; topped up 12 → `paid`. Bima paid 10, Citra pending → 75% | [`fc6945e2…`](https://stellar.expert/explorer/testnet/tx/fc6945e2b65f3a8b625ed03600ac55572685b164b4b2c6a1f6f860aa8742d836) · [`6871f7f4…`](https://stellar.expert/explorer/testnet/tx/6871f7f4017aadf459d557eda074b5296801f6f0f52972dae196623c445781fe) · [`f7c3b4f6…`](https://stellar.expert/explorer/testnet/tx/f7c3b4f6cfd76c9b4d37da70f66088539984dbb06602137be9146b4442c52107) |
| USDC split 12 USDC | Citra paid her 6 USDC share, matched by asset code + issuer + memo → 50% | [`336bd12d…`](https://stellar.expert/explorer/testnet/tx/336bd12dafcbb7ba5141139927e50652a69549e8f33949950567f8f2c235fa58) |
| Invoice 15 XLM | Client paid with invoice memo → `paid` | [`db885172…`](https://stellar.expert/explorer/testnet/tx/db885172dd0cdfb4d21685f5b1b46757757b4b9e1fe4b3ad91e4e0b8112fbdcb) |
| Savings goal 50 XLM | Two contributions 20 + 15 → 35/50 (70%), 2 contributors ranked | [`6479e630…`](https://stellar.expert/explorer/testnet/tx/6479e630e690ed5e4456bbb5e991dd9906958bdaa3685cc05d3cc516e62e936c) · [`6e56afb3…`](https://stellar.expert/explorer/testnet/tx/6e56afb3ff3f6f8cc2856df83773ed8fb4efaa34ecd02d7dcb5a055e8d80f636) |
| Bulk payout 10 XLM | Citra's 5 XLM detected → `sent`, Asel still `pending`; fee estimate 0.00002 XLM | [`cc7021db…`](https://stellar.expert/explorer/testnet/tx/cc7021db74e99ef9148bde924e1da09ecfb263e49a64adbb7340069c8abeaa3b) |
| Escrow 7 XLM | Claimable balance locked with `NOT(before unlock)` predicate, claimed after unlock | lock [`901f9586…`](https://stellar.expert/explorer/testnet/tx/901f958633d37d4dc1a11650c38421205523ee5a27489f570e25a56afdb12660) · claim [`40426832…`](https://stellar.expert/explorer/testnet/tx/4042683291326a5a779d2572bdcea9e0f71f1e1f9198663479d78a92cd933a5c) |

Honest note on the USDC demo: Circle's testnet USDC requires their
faucet, so the demo issues a throwaway test asset with code `USDC` from
`GAQX3FTM4I22NIJM6YN3HRP2637QU5ZPSOPCXITEUQHKMX7MNG4LUNRY` (trustlines +
funding txs in the evidence file). The asset code + issuer matching path
is identical; the app defaults to Circle's testnet issuer
`GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5` for real use,
and a payment in the wrong asset or from the wrong issuer never counts
(unit-tested).

### v1 demo — original split bill, 23 Dec 2026

Receiver `GC6APNFB2XS2SRHNVS7WEBB4WHOYITH4IX2RH6GGKIMK2OREWQMGM5LE`,
bill "Dinner split — OrbitSplit demo", 30 XLM split 3 ways:

| Share | Status | Transaction |
|---|---|---|
| Asel — 10 XLM, memo `os-518b2ea9-0` | ✅ paid | [`cb64ed07…b0db`](https://stellar.expert/explorer/testnet/tx/cb64ed07d3fcdcfb7a3d7e5316de7307fefb055126d6f831e7fcd55e61c1b0db) |
| Bima — 10 XLM, memo `os-518b2ea9-1` | ✅ paid | [`712d0c7a…ee67`](https://stellar.expert/explorer/testnet/tx/712d0c7ac73a615f6760a0b118be83f73a7d303dc3686fda7d513aa37601ee67) |
| Citra — 10 XLM, memo `os-518b2ea9-2` | ⏳ pending | agent still reminding |

The agent reconciled both payments from Horizon alone (67% progress) —
no manual "mark as paid" anywhere. Reproduce with `python demo_seed.py`.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python app.py            # hub on http://localhost:8765
.venv/bin/python agent.py          # reconciliation agent loop (all modules)
.venv/bin/python demo_v2.py        # full testnet proof, every module
.venv/bin/python demo_seed.py      # original v1 split-bill proof
.venv/bin/pip install pytest && .venv/bin/python -m pytest -q   # 27 tests
```

No environment variables or secrets required. State lives in a local
SQLite file (`orbitsplit.db`, override with `ORBITSPLIT_DB`).

## JSON API

```bash
# Weighted USDC bill with a deadline
curl -X POST localhost:8765/api/bills -H 'Content-Type: application/json' -d '{
  "title": "Team lunch", "receiver": "G...", "total": "12",
  "asset_code": "USDC", "deadline": "2026-12-30",
  "participants": [{"name": "Asel", "weight": 2},
                   {"name": "Bima", "weight": 1},
                   {"name": "Citra", "weight": 1}]}'

curl localhost:8765/api/bills                 # list bills
curl localhost:8765/api/bills/<id>            # one bill, shares + SEP-7 URIs
curl -X POST localhost:8765/api/bills/<id>/reconcile -d '{}'
curl localhost:8765/api/stats                 # combined hub statistics
```

The same pattern works for `/api/invoices`, `/api/goals`, `/api/payouts`
and `/api/escrows` (create, list, get, reconcile). Public pages:
`/bill/<id>`, `/invoice/<id>`, `/goal/<id>`, `/payout/<id>`; CSV export
at `/bill/<id>.csv` and `/payout/<id>.csv`.

## Architecture

```mermaid
flowchart LR
    subgraph OrbitSplit
        UI[Web hub + public pages<br/>app.py, stdlib only]
        API[JSON API]
        CORE[Core: split math, SEP-7,<br/>assets, deadlines<br/>orbitsplit.py]
        MOD[Invoices · Goals · Payouts · Escrow<br/>modules.py]
        AGENT[Reconciliation agent<br/>agent.py]
        DB[(SQLite JSON store)]
    end
    WALLET[Any Stellar wallet<br/>SEP-7 link / QR] -->|pays receiver directly<br/>asset + memo| STELLAR[(Stellar testnet)]
    UI --> CORE & MOD --> DB
    API --> CORE & MOD
    AGENT -->|polls payments<br/>join=transactions| HORIZON[Horizon API]
    HORIZON --> STELLAR
    AGENT -->|matches asset + memo,<br/>sums partials| DB
```

- `orbitsplit.py` — stroop-exact split math (largest-remainder rounding),
  participant parsing (equal/weighted/explicit), StrKey address
  validation, asset resolution (XLM/USDC/custom), memo + SEP-7 URI
  generation, SQLite store, Horizon payment fetching, reconciliation
  with partial/overpay/dedupe, escalating reminders, group summary, CSV.
- `modules.py` — invoices, savings goals, bulk payout plans, and
  claimable-balance escrow records + predicate builder, all reconciled
  by the same asset + memo engine.
- `app.py` — stdlib-only web hub: hero + combined stats, five module
  pages, shareable public pages, QR per obligation, copy-link/pay-link/
  summary buttons, progress rings, JSON API, CSV export. Responsive.
- `agent.py` — polling loop reconciling every module and printing
  escalating reminders.
- `demo_v2.py` / `demo_seed.py` — end-to-end testnet proofs with
  throwaway Friendbot accounts; evidence in `docs/demo-v2.json`.
- `tests/` — 27 tests: split math, partial/overpay/dedupe, multi-asset
  matching, deadlines, every module, escrow predicates, API + pages.

Design choices worth noting: reconciliation is **idempotent** (re-running
against the same Horizon page never double-counts), wrong-asset or
wrong-issuer payments never count, and old v1 records migrate in place.
Escrow signing stays in the user's wallet — the hub records terms and
explains the flow; `demo_v2.py` proves the on-chain mechanics.

## Who it's for

Friend groups, kos/boarding-house mates, arisan circles, freelancers,
event organizers, and small communities in places where Stellar's cheap,
fast, memo-carrying payments beat card rails — starting with Indonesia,
where split-bill ("patungan") and arisan are daily rituals and the
tracking is still done by screenshot.

## Honest status / roadmap

Working and proven on testnet: all five modules, weighted/explicit
splits, partial + overpayments, XLM/USDC, deadlines/overdue, public
pages, JSON API, CSV, agent reminders, claimable-balance escrow
lock → claim. Not yet: mainnet toggle in the UI (one constant today),
chat reminders (WhatsApp/Telegram), recurring bills/invoices, SEP-7
`tx` signing flow for escrow creation from the browser, multi-signature
or Soroban escrow modes, and authentication/multi-user hosting (the hub
is single-operator today; public pages are read-only by design). The
memo scheme is the trust anchor for reconciliation; payments without
the memo are invisible to the agent by design.

## License

MIT
