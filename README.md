# 🛰️ OrbitSplit — group payments on Stellar

**The problem.** Money between people is rarely one payment — anywhere in
the world. It's rent and utilities split by roommates, a team dinner where
one person pays half now, a freelancer invoice a client in another country
settles late, a group trip fund everyone chips into, a payout run to twenty
contributors across time zones, a deposit held until a job is done. Payment
apps solve the transfer; nobody solves the *tracking* — so it lives in
group-chat screenshots and "who already paid?".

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

## Six modules, one agent

| Module | What it does | On-chain proof |
|---|---|---|
| 🧾 **Split bills** | Equal, **weighted** (`Ava:2, Mateo:1, Yuki:1`) or **explicit** (`Ava=20, Mateo=10`) shares — stroop-exact, mixing allowed. Partial payments sum up, overpayments recorded, deadline + overdue status, shareable public page `/bill/<id>`, CSV export, copy-paste group summary. | ✅ testnet |
| 📄 **Invoices** | Client, amount, due date; draft → sent → partial → paid / overdue. Public invoice page with SEP-7 link + QR. | ✅ testnet |
| 🎯 **Savings goals** | One target, many contributors, one memo. Live progress, contributor leaderboard, deadline. | ✅ testnet |
| 💸 **Bulk payouts** | Recipient list → per-person SEP-7 links, CSV plan, fee estimate; items flip to *sent* as payments land on Horizon. | ✅ testnet |
| 🔐 **Escrow** | Funds locked in a Stellar **claimable balance** with time predicates: claimant claims after unlock, sender reclaims later if never claimed. Neither side trusts OrbitSplit. | ✅ testnet |
| 🌐 **Deposit / Withdraw** | Multi-chain money rails: validated deposit address + QR per chain (Stellar, Ethereum, Base, Polygon, BNB Chain, Arbitrum, Solana, Bitcoin), withdrawal requests with status tracking, Stellar anchor fiat on/off-ramp discovery (SEP-24/31), and QRIS local pay-in for Indonesia. | ⚠️ see honesty box below |

Cross-cutting: **global by design** — English UI, UTC deadlines, and any
Stellar asset in SEP-7 URIs and reconciliation: XLM, USDC (Circle testnet
issuer by default), EURC, or another currency/tokenized asset by code +
issuer, so groups can settle in the asset that fits their country or team,
escalating agent reminders (friendly → due-soon → 🔥 overdue), a modern
responsive dashboard with combined statistics, and a **JSON API**.

![Public bill page with weighted shares, partial-payment receipts and QR codes](docs/bill-page.png)

![Deposit / Withdraw rails: multi-chain transfers, Stellar anchor discovery, QRIS](docs/rails.png)

### Money rails — what is real, what is demo

Group payments settle on Stellar, but people hold money everywhere, so
`/rails` speaks every common rail:

- **Stellar (native):** SEP-7 deposit URIs reconciled by memo, plus live
  **anchor discovery** — the page reads the Stellar test anchor's
  `stellar.toml` and SEP-24 `/info` (deposit/withdraw for SRT, USDC, XLM)
  and lays out the SEP-10 → SEP-24 interactive → SEP-31 flow. Starting an
  interactive session needs a SEP-10 token signed in *your* wallet;
  OrbitSplit prepares everything up to that signature and never holds a
  secret key.
- **Ethereum / Base / Polygon / BNB Chain / Arbitrum:** EIP-55
  checksum-validated addresses (pure-Python Keccak-256, since
  `hashlib.sha3_256` is not Keccak), EIP-681 URIs for native coin and
  ERC-20 USDC transfers with the correct chain id and canonical Circle
  USDC contracts, wrong-chain warnings on every instruction.
- **Solana:** base58-validated addresses, Solana Pay URIs (SOL + USDC
  SPL). **Bitcoin:** bech32/base58check validation, BIP-21 URIs.
- **Withdrawals** are tracked requests (`planned → awaiting → sent →
  confirmed`, tx hash recorded) — OrbitSplit never custodies funds on
  any chain and does not operate a bridge; cross-chain moves go through
  an anchor/bridge the user chooses, and the UI says so.
- **QRIS (Indonesia):** spec-shaped EMVCo merchant-presented payloads —
  dynamic amount, bill reference, valid CRC-16 — generated locally.
  ⚠️ **Demo only:** these payloads are *not* registered with Bank
  Indonesia and will not settle in a banking/e-wallet app. Production
  QRIS requires a merchant account with a licensed acquirer (PJSP);
  OrbitSplit only formats the payload such an account would issue.

## Verified on Stellar testnet

### v2 demo — every module, 23 Dec 2026

Receiver `GD77IMKGAX7BMTDJYW6KWJ7GW2CHKPYXE4N3H3RIZT3NMCXYOXOANLIB`.
Full machine-readable evidence in [`docs/demo-v2.json`](docs/demo-v2.json);
reproduce with `python demo_v2.py` (throwaway Friendbot accounts only).

| Flow | Result | Transaction(s) |
|---|---|---|
| Weighted split 40 XLM (`Ava:2, Mateo:1, Yuki:1` → 20/10/10) | Ava paid **8 partial**, agent showed `partial`; topped up 12 → `paid`. Mateo paid 10, Yuki pending → 75% | [`9e6a08b4…`](https://stellar.expert/explorer/testnet/tx/9e6a08b4e8be019ba00f39197dd628f2ba7c21e37513d6824f7cbad64a958d53) · [`812c2325…`](https://stellar.expert/explorer/testnet/tx/812c232501bc0e4b3be1cad4e34bd4dbbe393bf2956c6218456d94c059c7d49c) · [`23d93f07…`](https://stellar.expert/explorer/testnet/tx/23d93f07eef4ccf0d5a1d212c9e9d481b70e2bf04a4a46696df68dad12cc91aa) |
| USDC split 12 USDC | Yuki paid her 6 USDC share, matched by asset code + issuer + memo → 50% | [`a778582e…`](https://stellar.expert/explorer/testnet/tx/a778582eba5c371ead69c382916a3f1870f9df9aa183451cee0dd1826f9a063c) |
| Invoice 15 XLM | Client paid with invoice memo → `paid` | [`7e2238aa…`](https://stellar.expert/explorer/testnet/tx/7e2238aa360c25557ad1ea75cde314747479d9bba2ff8ba033ebe71804cd0957) |
| Savings goal 50 XLM | Two contributions 20 + 15 → 35/50 (70%), 2 contributors ranked | [`ea9d637b…`](https://stellar.expert/explorer/testnet/tx/ea9d637be4f72a8a7db718597f8c786413df94a27d360a1d1fa0e0a0dbf88cef) · [`a5442aa9…`](https://stellar.expert/explorer/testnet/tx/a5442aa97d788c4efc12010f9628a2f074599ddf8ad9218583e5bdb052f0dc3c) |
| Bulk payout 10 XLM | Yuki's 5 XLM detected → `sent`, Ava still `pending`; fee estimate 0.00002 XLM | [`43728711…`](https://stellar.expert/explorer/testnet/tx/43728711e274fcadfb4aa9ba33357e3ce99e41fa2d3d68dc86f9b477221e79c6) |
| Escrow 7 XLM | Claimable balance locked with `NOT(before unlock)` predicate, claimed after unlock | lock [`8fefb44d…`](https://stellar.expert/explorer/testnet/tx/8fefb44daae1fb105af0fe47ebc986bbd12e9b926568520577996b342c0d48a5) · claim [`6de0e260…`](https://stellar.expert/explorer/testnet/tx/6de0e260534520efe3611863920a8607579cbdfdfb62c381a09974853eb023eb) |

Honest note on the USDC demo: Circle's testnet USDC requires their
faucet, so the demo issues a throwaway test asset with code `USDC` from
`GCZ3KNWJ3ARDZCEU7I4CFOUUL7FPIFJWJ7LL2USXTBBNXKSMZHGDOBAP` (trustlines +
funding txs in the evidence file). The asset code + issuer matching path
is identical; the app defaults to Circle's testnet issuer
`GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5` for real use,
and a payment in the wrong asset or from the wrong issuer never counts
(unit-tested).

### v1 demo — original split bill, 23 Dec 2026

Receiver `GCJR25RWPLSG7VYDJNH74LGHZ34NS52TCR2SBOE7BKBCBQE7TPKPB3JJ`,
bill "Team dinner — OrbitSplit demo", 30 XLM split 3 ways:

| Share | Status | Transaction |
|---|---|---|
| Ava — 10 XLM, memo `os-4bffce3b-0` | ✅ paid | [`dd186add…c8d`](https://stellar.expert/explorer/testnet/tx/dd186adda4c9adda5be99a4815bff9c049ecb8af5fb9cd201c128a600b3b2c8d) |
| Mateo — 10 XLM, memo `os-4bffce3b-1` | ✅ paid | [`c2dbb14d…b1d`](https://stellar.expert/explorer/testnet/tx/c2dbb14d45a6340710b3c335e76c3238d4614cec1bbf6ae172c06c3646f7bb1d) |
| Yuki — 10 XLM, memo `os-4bffce3b-2` | ⏳ pending | agent still reminding |

The agent reconciled both payments from Horizon alone (67% progress) —
no manual "mark as paid" anywhere. Reproduce with `python demo_seed.py`.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python app.py            # hub on http://localhost:8765
.venv/bin/python agent.py          # reconciliation agent loop (all modules)
.venv/bin/python demo_v2.py        # full testnet proof, every module
.venv/bin/python demo_seed.py      # original v1 split-bill proof
.venv/bin/pip install pytest && .venv/bin/python -m pytest -q   # 37 tests
```

No environment variables or secrets required. State lives in a local
SQLite file (`orbitsplit.db`, override with `ORBITSPLIT_DB`).

## JSON API

```bash
# Weighted USDC bill with a deadline
curl -X POST localhost:8765/api/bills -H 'Content-Type: application/json' -d '{
  "title": "Team lunch", "receiver": "G...", "total": "12",
  "asset_code": "USDC", "deadline": "2026-12-30",
  "participants": [{"name": "Ava", "weight": 2},
                   {"name": "Mateo", "weight": 1},
                   {"name": "Yuki", "weight": 1}]}'

curl localhost:8765/api/bills                 # list bills
curl localhost:8765/api/bills/<id>            # one bill, shares + SEP-7 URIs
curl -X POST localhost:8765/api/bills/<id>/reconcile -d '{}'
curl localhost:8765/api/stats                 # combined hub statistics
```

The same pattern works for `/api/invoices`, `/api/goals`, `/api/payouts`
and `/api/escrows` (create, list, get, reconcile). Money rails:
`GET /api/rails` (chain registry + QRIS/anchor info),
`POST /api/transfers` (deposit/withdrawal on any chain, or QRIS),
`POST /api/transfers/<id>/advance` (status + tx hash). Public pages:
`/bill/<id>`, `/invoice/<id>`, `/goal/<id>`, `/payout/<id>`,
`/transfer/<id>`; CSV export at `/bill/<id>.csv` and `/payout/<id>.csv`.

## Architecture

```mermaid
flowchart LR
    subgraph OrbitSplit
        UI[Web hub + public pages<br/>app.py, stdlib only]
        API[JSON API]
        CORE[Core: split math, SEP-7,<br/>assets, deadlines<br/>orbitsplit.py]
        MOD[Invoices · Goals · Payouts · Escrow<br/>modules.py]
        RAILS[Multi-chain rails + QRIS<br/>rails.py]
        AGENT[Reconciliation agent<br/>agent.py]
        DB[(SQLite JSON store)]
    end
    WALLET[Any Stellar wallet<br/>SEP-7 link / QR] -->|pays receiver directly<br/>asset + memo| STELLAR[(Stellar testnet)]
    UI --> CORE & MOD & RAILS --> DB
    API --> CORE & MOD & RAILS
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
- `rails.py` — multi-chain deposit/withdrawal instructions (EIP-55 /
  base58 / bech32 validation, EIP-681 / Solana Pay / BIP-21 / SEP-7
  URIs), Stellar anchor discovery (SEP-24/31), QRIS EMVCo payload
  builder + parser, transfer records with status lifecycle.
- `app.py` — stdlib-only web hub: hero + combined stats, six module
  pages, shareable public pages, QR per obligation, copy-link/pay-link/
  summary buttons, progress rings, JSON API, CSV export. Responsive.
- `agent.py` — polling loop reconciling every module and printing
  escalating reminders.
- `demo_v2.py` / `demo_seed.py` — end-to-end testnet proofs with
  throwaway Friendbot accounts; evidence in `docs/demo-v2.json`.
- `tests/` — 37 tests: split math, partial/overpay/dedupe, multi-asset
  matching, deadlines, every module, escrow predicates, API + pages,
  Keccak/EIP-55 vectors, per-chain URIs, QRIS round-trip, transfers.

Design choices worth noting: reconciliation is **idempotent** (re-running
against the same Horizon page never double-counts), wrong-asset or
wrong-issuer payments never count, and old v1 records migrate in place.
Escrow signing stays in the user's wallet — the hub records terms and
explains the flow; `demo_v2.py` proves the on-chain mechanics.

## Who it's for

Roommates splitting rent and utilities, friends funding group trips,
freelancers and agencies invoicing clients across borders, remote teams and
creator communities paying contributors worldwide, event organizers, DAOs,
and families coordinating shared expenses across countries — anywhere
Stellar's cheap, fast, memo-carrying payments beat card rails and the
tracking is still done by screenshot.

## Honest status / roadmap

Working and proven on testnet: all six modules, weighted/explicit
splits, partial + overpayments, XLM/USDC/custom Stellar assets, UTC deadlines/overdue, public
pages, JSON API, CSV, agent reminders, claimable-balance escrow
lock → claim. Not yet: mainnet toggle in the UI (one constant today),
chat reminders (major messaging apps), recurring bills/invoices, SEP-7
`tx` signing flow for escrow creation from the browser, multi-signature
or Soroban escrow modes, and authentication/multi-user hosting (the hub
is single-operator today; public pages are read-only by design). The
memo scheme is the trust anchor for reconciliation; payments without
the memo are invisible to the agent by design. Money rails are
instruction + tracking only: no custody, no bridge operation, QRIS
payloads are unregistered demos, and SEP-24 interactive sessions start
in the user's wallet (see the honesty box above).

## License

MIT
