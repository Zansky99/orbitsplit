# 🛰️ OrbitSplit — split bills, settled on Stellar

**The problem.** Splitting a bill with friends means one person fronts the
money, then spends days in the group chat asking "who already paid?".
Payment apps solve the transfer; nobody solves the *tracking*.

**OrbitSplit** turns a bill into per-person Stellar payment requests and
lets an agent do the nagging:

1. Create a bill: title, receiver address, total XLM, participant names.
2. Each share gets an exact amount (stroop-perfect rounding), a unique
   text memo, a **SEP-7 `web+stellar:pay` link**, and a QR code.
3. Payers pay the receiver **directly** from any Stellar wallet — no
   custodian, no escrow contract, OrbitSplit never touches funds.
4. The **reconciliation agent** polls Horizon, matches native-XLM payments
   by memo + amount, marks shares paid, and stores the transaction hash as
   a public receipt. Short payments with the right memo do **not** count.
5. The dashboard shows live progress; the agent prints reminders for
   whoever still owes.

Built for **Stellar Hacks: Full Orbit** (Dec 2026). Runs on **testnet**
today; the same code points at mainnet Horizon by changing one constant.

## Verified on Stellar testnet

Demo run, 23 Dec 2026 — receiver
`GC6APNFB2XS2SRHNVS7WEBB4WHOYITH4IX2RH6GGKIMK2OREWQMGM5LE`,
bill "Dinner split — OrbitSplit demo", 30 XLM split 3 ways:

| Share | Status | Transaction |
|---|---|---|
| Asel — 10 XLM, memo `os-518b2ea9-0` | ✅ paid | [`cb64ed07…b0db`](https://stellar.expert/explorer/testnet/tx/cb64ed07d3fcdcfb7a3d7e5316de7307fefb055126d6f831e7fcd55e61c1b0db) |
| Bima — 10 XLM, memo `os-518b2ea9-1` | ✅ paid | [`712d0c7a…ee67`](https://stellar.expert/explorer/testnet/tx/712d0c7ac73a615f6760a0b118be83f73a7d303dc3686fda7d513aa37601ee67) |
| Citra — 10 XLM, memo `os-518b2ea9-2` | ⏳ pending | agent still reminding |

The agent reconciled both payments from Horizon alone (67% progress) —
no manual "mark as paid" anywhere. Reproduce it yourself with
`python demo_seed.py` (throwaway Friendbot accounts only).

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python app.py            # dashboard on http://localhost:8765
.venv/bin/python agent.py          # reconciliation agent loop
.venv/bin/python demo_seed.py      # end-to-end testnet proof
.venv/bin/python -m pytest -q      # tests (pip install pytest first)
```

No environment variables or secrets required. State lives in a local
SQLite file (`orbitsplit.db`, override with `ORBITSPLIT_DB`).

## How it works

- `orbitsplit.py` — split math (exact to the stroop, remainder to the
  first share), memo + SEP-7 URI generation, SQLite store, Horizon
  payment fetching (`join=transactions` to read memos), reconciliation.
- `app.py` — stdlib-only web dashboard: create bills, QR per share,
  progress bar, receipt links to stellar.expert, one-click agent run.
- `agent.py` — polling loop that reconciles all open bills and prints
  ✅ paid / ⏳ still-owes lines.
- `demo_seed.py` — funds fresh testnet accounts via Friendbot, pays
  shares for real, and proves reconciliation end to end.

## Who it's for

Friend groups, kos/boarding-house mates, event organizers, and small
communities in places where Stellar's cheap, fast, memo-carrying payments
beat card rails — starting with Indonesia, where split-bill ("patungan")
is a daily ritual and the tracking is still done by screenshot.

## Honest status / roadmap

Working: split + SEP-7/QR requests, agent reconciliation, dashboard,
receipts, tests. Not yet: multi-asset shares (USDC), mainnet toggle in
the UI, chat reminders (WhatsApp/Telegram), recurring bills. The memo
scheme is the trust anchor today; a Soroban escrow mode is a possible
next orbit, deliberately not required for the core flow.

## License

MIT
