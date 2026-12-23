"""OrbitSplit web hub (stdlib only): split bills, invoices, savings
goals, bulk payouts and claimable-balance escrow — one dashboard, plus a
JSON API and shareable public pages per bill/invoice/goal/payout.

Run: python app.py  ->  http://localhost:8765
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import os
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import segno

from modules import (Escrow, Goal, Invoice, Payout, create_escrow_record,
                     create_goal, create_invoice, create_payout,
                     goal_summary, payout_csv, reconcile_goal,
                     reconcile_invoice, reconcile_payout)
from orbitsplit import (Bill, Store, bill_csv, create_bill, fmt_amount,
                        fmt_deadline, reconcile, summary_text)
from rails import (CHAINS, QRIS_DEMO_WARNING, Transfer, advance_transfer,
                   anchor_discovery, chain_info, create_transfer,
                   deposit_instruction)

CSS = """
:root{--bg:#070b18;--panel:#111830;--panel2:#16203f;--line:#26335e;
--text:#eef1ff;--muted:#9aa7cf;--accent:#6d8dff;--accent2:#34d399;
--warn:#fbbf24;--bad:#fb7185;--radius:16px}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,
'Segoe UI',sans-serif;background:radial-gradient(1100px 520px at 85% -10%,
#1d2c63 0,transparent 60%),radial-gradient(800px 420px at -10% 0,#123b33 0,
transparent 55%),var(--bg);color:var(--text);min-height:100vh}
a{color:#8fd3ff;text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1080px;margin:0 auto;padding:0 1rem 3.5rem}
nav{position:sticky;top:0;z-index:5;backdrop-filter:blur(10px);
background:rgba(7,11,24,.82);border-bottom:1px solid var(--line)}
nav .wrap{display:flex;gap:.4rem;align-items:center;padding-top:.65rem;
padding-bottom:.65rem;flex-wrap:wrap}
.logo{font-weight:800;font-size:1.15rem;margin-right:auto;color:var(--text)}
.logo span{color:var(--accent2)}
nav a.tab{padding:.42rem .8rem;border-radius:999px;color:var(--muted);
font-weight:600;font-size:.92rem}
nav a.tab.active,nav a.tab:hover{background:var(--panel2);color:var(--text);
text-decoration:none}
.hero{padding:2.6rem 0 1.4rem;animation:rise .5s ease both}
.hero h1{font-size:clamp(1.9rem,5vw,3.1rem);margin:.2rem 0;line-height:1.08}
.hero h1 .grad{background:linear-gradient(90deg,#8fd3ff,#34d399);
-webkit-background-clip:text;background-clip:text;color:transparent}
.hero p{color:var(--muted);max-width:44rem;font-size:1.05rem;line-height:1.55}
.pill{display:inline-block;padding:.25rem .7rem;border:1px solid var(--line);
border-radius:999px;color:var(--muted);font-size:.82rem;font-weight:600}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
gap:.8rem;margin:1.2rem 0}
.stat{background:linear-gradient(160deg,var(--panel2),var(--panel));
border:1px solid var(--line);border-radius:var(--radius);padding:1rem}
.stat b{font-size:1.55rem;display:block}
.stat span{color:var(--muted);font-size:.85rem}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));
gap:1rem;margin:1rem 0}
.card{background:linear-gradient(165deg,var(--panel2),var(--panel));
border:1px solid var(--line);border-radius:var(--radius);
padding:1.1rem 1.2rem;animation:rise .45s ease both}
.card h2,.card h3{margin:.15rem 0 .5rem}
.muted{color:var(--muted)}.small{font-size:.86rem}
.row{display:flex;gap:.6rem;align-items:center;flex-wrap:wrap}
.spread{display:flex;justify-content:space-between;align-items:center;gap:.6rem}
.badge{padding:.16rem .6rem;border-radius:999px;font-size:.76rem;
font-weight:700;letter-spacing:.02em;border:1px solid var(--line)}
.badge.paid,.badge.settled,.badge.sent,.badge.reached,.badge.claimable,
.badge.done{background:rgba(52,211,153,.16);color:#6ee7b7}
.badge.partial,.badge.collecting,.badge.open{background:rgba(251,191,36,.14);
color:#fcd34d}
.badge.overdue{background:rgba(251,113,133,.16);color:#fda4af}
.badge.pending,.badge.draft,.badge.planned,.badge.locked{
background:rgba(154,167,207,.14);color:#c3cbec}
.badge.asset{background:rgba(109,141,255,.16);color:#a9bcff}
.bar{background:#0b1230;border:1px solid var(--line);border-radius:999px;
height:12px;overflow:hidden;margin:.55rem 0}
.fill{height:100%;border-radius:999px;background:linear-gradient(90deg,
var(--accent),var(--accent2));transition:width .9s ease}
.fill.overdue{background:linear-gradient(90deg,#fb7185,#fbbf24)}
.avatar{width:34px;height:34px;border-radius:50%;display:inline-flex;
align-items:center;justify-content:center;font-weight:800;font-size:.8rem;
color:#0b1020;flex:none}
.avatars{display:flex}.avatars .avatar{margin-left:-8px;border:2px solid var(--panel)}
.avatars .avatar:first-child{margin-left:0}
table{width:100%;border-collapse:collapse;margin:.6rem 0}
td,th{padding:.55rem .35rem;border-bottom:1px solid var(--line);
text-align:left;vertical-align:middle}
th{color:var(--muted);font-size:.8rem;text-transform:uppercase;
letter-spacing:.05em}
code{word-break:break-all;font-size:.86em;color:#bcd0ff}
input,select,textarea{padding:.6rem .7rem;border-radius:10px;width:100%;
border:1px solid var(--line);background:#0b1230;color:var(--text);
font:inherit;margin:.25rem 0 .7rem}
textarea{min-height:96px}
label{font-size:.86rem;color:var(--muted);font-weight:600}
button,.btn{display:inline-block;padding:.55rem 1rem;border-radius:10px;
border:1px solid var(--line);background:#1b2a57;color:var(--text);
cursor:pointer;font:inherit;font-weight:650;font-size:.92rem}
button:hover,.btn:hover{background:#24376e;text-decoration:none}
button.primary,.btn.primary{background:linear-gradient(90deg,#2563eb,#0d9488);
border:none;color:#fff}
.btn.ghost{background:transparent}
.qr{background:#fff;padding:6px;border-radius:10px;display:inline-block;
line-height:0}.qr svg{width:92px;height:92px}
pre.summary{background:#0b1230;border:1px solid var(--line);border-radius:12px;
padding:.9rem;white-space:pre-wrap;font:inherit;font-size:.92rem}
.empty{border:1.5px dashed var(--line);border-radius:var(--radius);
padding:2rem 1.2rem;text-align:center;color:var(--muted);margin:1rem 0}
.empty b{color:var(--text);font-size:1.05rem}
.module-icon{font-size:1.7rem}
.ring{transform:rotate(-90deg)}
.ring .track{stroke:#0b1230}.ring .prog{stroke:url(#grad);
transition:stroke-dashoffset .9s ease}
#toast{position:fixed;bottom:1.2rem;left:50%;transform:translateX(-50%)
translateY(80px);background:#13204a;border:1px solid var(--line);
padding:.65rem 1.1rem;border-radius:999px;transition:transform .3s ease;
z-index:9;font-weight:650}
#toast.show{transform:translateX(-50%)}
@keyframes rise{from{opacity:0;transform:translateY(10px)}to{opacity:1}}
@media(max-width:640px){.grid{grid-template-columns:1fr}
td,th{padding:.45rem .2rem}.qr svg{width:72px;height:72px}
nav a.tab{padding:.35rem .55rem;font-size:.85rem}}
"""

JS = """
function copyText(text, btn){
  const done=()=>{const t=document.getElementById('toast');
    t.textContent='Copied ✓';t.classList.add('show');
    setTimeout(()=>t.classList.remove('show'),1600);};
  if(navigator.clipboard&&window.isSecureContext){
    navigator.clipboard.writeText(text).then(done).catch(()=>fallback());
  } else fallback();
  function fallback(){const ta=document.createElement('textarea');
    ta.value=text;document.body.appendChild(ta);ta.select();
    try{document.execCommand('copy');done();}catch(e){}
    ta.remove();}
}
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-copy]');
  if(b)copyText(b.dataset.copy,b);
});
"""


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def short_addr(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}" if len(address) > 12 else address


def money(amount, asset: str) -> str:
    return f"{fmt_amount(amount)} {asset}"


def avatar(name: str) -> str:
    hue = int(hashlib.md5(name.encode()).hexdigest()[:4], 16) % 360
    initials = "".join(part[0] for part in name.split()[:2]).upper() or "?"
    return (f'<span class="avatar" title="{esc(name)}" '
            f'style="background:hsl({hue} 75% 72%)">{esc(initials)}</span>')


def badge(text: str, cls: str | None = None) -> str:
    return f'<span class="badge {esc(cls or text)}">{esc(text)}</span>'


def progress_bar(progress: float, overdue: bool = False) -> str:
    cls = "fill overdue" if overdue else "fill"
    return (f'<div class="bar"><div class="{cls}" '
            f'style="width:{max(0.0, min(100.0, progress)):.1f}%"></div></div>')


def progress_ring(progress: float, label: str) -> str:
    r, circ = 26, 2 * 3.14159 * 26
    offset = circ * (1 - max(0.0, min(100.0, progress)) / 100)
    return f"""<span style="position:relative;display:inline-block;width:64px;height:64px">
<svg class="ring" width="64" height="64" viewBox="0 0 64 64">
<defs><linearGradient id="grad"><stop offset="0%" stop-color="#6d8dff"/>
<stop offset="100%" stop-color="#34d399"/></linearGradient></defs>
<circle class="track" cx="32" cy="32" r="{r}" fill="none" stroke-width="7"/>
<circle class="prog" cx="32" cy="32" r="{r}" fill="none" stroke-width="7"
stroke-linecap="round" stroke-dasharray="{circ:.1f}"
stroke-dashoffset="{offset:.1f}"/></svg>
<span style="position:absolute;inset:0;display:flex;align-items:center;
justify-content:center;font-weight:800;font-size:.82rem">{esc(label)}</span></span>"""


def qr_svg(uri: str) -> str:
    buf = io.BytesIO()
    segno.make(uri, error="m").save(buf, kind="svg", scale=3, border=1)
    return f'<span class="qr">{buf.getvalue().decode()}</span>'


def copy_btn(text: str, label: str) -> str:
    return f'<button type="button" data-copy="{esc(text)}">{esc(label)}</button>'


def tx_link(tx_hash: str | None) -> str:
    if not tx_hash:
        return ""
    return (f'<a target="_blank" rel="noopener" '
            f'href="https://stellar.expert/explorer/testnet/tx/{esc(tx_hash)}">'
            f'receipt ↗</a>')


NAV = [("/", "Overview"), ("/split", "🧾 Split"), ("/invoices", "📄 Invoices"),
       ("/goals", "🎯 Goals"), ("/payouts", "💸 Payouts"), ("/escrow", "🔐 Escrow"),
       ("/rails", "🌐 Deposit / Withdraw")]


def layout(body: str, active: str = "/", title: str = "OrbitSplit") -> bytes:
    tabs = "".join(
        f'<a class="tab{" active" if path == active else ""}" href="{path}">'
        f'{label}</a>' for path, label in NAV)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} — OrbitSplit</title><style>{CSS}</style></head><body>
<nav><div class="wrap"><a class="logo" href="/">🛰️ Orbit<span>Split</span></a>
{tabs}</div></nav>
<div class="wrap">{body}</div><div id="toast"></div>
<script>{JS}</script></body></html>""".encode()


def asset_fields(selected: str = "XLM") -> str:
    """Global asset picker: XLM/USDC presets plus any Stellar asset.

    Stellar hosts many currency and tokenized-asset issuers worldwide, so
    the code is free text (with suggestions) rather than a two-currency
    dropdown. Non-preset assets require their issuer address.
    """
    return f"""<label>Currency / Stellar asset code</label>
<input name="asset_code" value="{esc(selected)}" list="asset-codes"
placeholder="XLM, USDC, EURC, or any Stellar asset code" required>
<datalist id="asset-codes"><option value="XLM"></option>
<option value="USDC"></option><option value="EURC"></option></datalist>
<label>Asset issuer (required except XLM; USDC defaults to Circle testnet)</label>
<input name="asset_issuer" placeholder="G... issuer address for EURC or another asset">"""


def empty_state(icon: str, title: str, text: str) -> str:
    return (f'<div class="empty"><div class="module-icon">{icon}</div>'
            f'<b>{esc(title)}</b><p>{esc(text)}</p></div>')


# --------------------------------------------------------------------------
# Cards
# --------------------------------------------------------------------------

def bill_card(bill: Bill, base: str) -> str:
    status = bill.status_label()
    avatars = "".join(avatar(s.name) for s in bill.shares[:6])
    return f"""<div class="card"><div class="spread">
<h3><a href="/bill/{bill.id}">{esc(bill.title)}</a></h3>
{progress_ring(bill.progress, f"{bill.progress:.0f}%")}</div>
<div class="row">{badge(status)}{badge(bill.asset_code, "asset")}
{'<span class="badge overdue">deadline passed</span>' if bill.is_overdue() else ''}
<span class="muted small">{money(bill.paid_total, bill.asset_code)} of
{money(bill.total, bill.asset_code)} collected</span></div>
{progress_bar(bill.progress, bill.is_overdue())}
<div class="spread"><span class="avatars">{avatars}</span>
<span class="muted small">{sum(1 for s in bill.shares if s.status == 'paid')}/
{len(bill.shares)} paid</span></div>
<p class="small muted">Receiver <code>{short_addr(bill.receiver)}</code>
{f"· due {fmt_deadline(bill.deadline)}" if bill.deadline else ""}</p>
<div class="row"><a class="btn primary" href="/bill/{bill.id}">Open</a>
{copy_btn(f"{base}/bill/{bill.id}", "Copy link")}
<a class="btn ghost" href="/bill/{bill.id}.csv">CSV</a></div></div>"""


def invoice_card(inv: Invoice, base: str) -> str:
    return f"""<div class="card"><div class="spread">
<h3><a href="/invoice/{inv.id}">{esc(inv.description or 'Invoice')}</a></h3>
{progress_ring(inv.progress, f"{inv.progress:.0f}%")}</div>
<div class="row">{badge(inv.status())}{badge(inv.asset_code, "asset")}
<span class="muted small">for {esc(inv.client)}</span></div>
{progress_bar(inv.progress, inv.status() == "overdue")}
<p class="small muted">{money(inv.paid_dec, inv.asset_code)} of
{money(inv.amount_dec, inv.asset_code)} received
{f"· due {fmt_deadline(inv.due_date)}" if inv.due_date else ""}</p>
<div class="row"><a class="btn primary" href="/invoice/{inv.id}">Open</a>
{copy_btn(f"{base}/invoice/{inv.id}", "Copy link")}</div></div>"""


def goal_card(goal: Goal, base: str) -> str:
    return f"""<div class="card"><div class="spread">
<h3><a href="/goal/{goal.id}">{esc(goal.title)}</a></h3>
{progress_ring(goal.progress, f"{goal.progress:.0f}%")}</div>
<div class="row">{badge(goal.status())}{badge(goal.asset_code, "asset")}
<span class="muted small">{len(goal.contributors())} contributors</span></div>
{progress_bar(goal.progress, goal.is_overdue())}
<p class="small muted">{money(goal.collected, goal.asset_code)} of
{money(goal.target_dec, goal.asset_code)} target
{f"· deadline {fmt_deadline(goal.deadline)}" if goal.deadline else ""}</p>
<div class="row"><a class="btn primary" href="/goal/{goal.id}">Open</a>
{copy_btn(f"{base}/goal/{goal.id}", "Copy link")}</div></div>"""


def payout_card(payout: Payout, base: str) -> str:
    status = "done" if payout.done else (
        "partial" if payout.sent_total > 0 else "open")
    return f"""<div class="card"><div class="spread">
<h3><a href="/payout/{payout.id}">{esc(payout.title)}</a></h3>
{progress_ring(payout.progress, f"{payout.progress:.0f}%")}</div>
<div class="row">{badge(status)}{badge(payout.asset_code, "asset")}
<span class="muted small">{len(payout.items)} recipients · est. fee
{fmt_amount(payout.fee_estimate_xlm)} XLM</span></div>
{progress_bar(payout.progress)}
<p class="small muted">{money(payout.sent_total, payout.asset_code)} of
{money(payout.total, payout.asset_code)} sent</p>
<div class="row"><a class="btn primary" href="/payout/{payout.id}">Open</a>
<a class="btn ghost" href="/payout/{payout.id}.csv">CSV plan</a></div></div>"""


def escrow_card(escrow: Escrow) -> str:
    return f"""<div class="card"><div class="spread"><h3>{esc(escrow.title)}</h3>
{badge(escrow.status())}</div>
<p class="small">{esc(escrow.terms())}</p>
<p class="small muted">Sender <code>{short_addr(escrow.sender)}</code> →
claimant <code>{short_addr(escrow.claimant)}</code></p>
<div class="row">{tx_link(escrow.create_tx)}
{('<span class="small muted">claim:</span> ' + tx_link(escrow.claim_tx))
 if escrow.claim_tx else ""}</div></div>"""


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------

def stats_for(store: Store) -> dict:
    bills = store.all()
    invoices = store.list("invoices", Invoice)
    goals = store.list("goals", Goal)
    payouts = store.list("payouts", Payout)
    escrows = store.list("escrows", Escrow)
    collected: dict[str, Decimal] = {}
    for bill in bills:
        collected[bill.asset_code] = collected.get(bill.asset_code, Decimal(0)) \
            + bill.paid_total
    for inv in invoices:
        collected[inv.asset_code] = collected.get(inv.asset_code, Decimal(0)) \
            + inv.paid_dec
    for goal in goals:
        collected[goal.asset_code] = collected.get(goal.asset_code, Decimal(0)) \
            + goal.collected
    return {
        "bills": len(bills),
        "bills_settled": sum(1 for b in bills if b.settled),
        "invoices": len(invoices),
        "invoices_paid": sum(1 for i in invoices if i.status() == "paid"),
        "goals": len(goals),
        "goals_reached": sum(1 for g in goals if g.reached),
        "payouts": len(payouts),
        "payout_items_sent": sum(1 for p in payouts for i in p.items
                                 if i.status == "sent"),
        "payout_items": sum(len(p.items) for p in payouts),
        "escrows": len(escrows),
        "transfers": len(store.list("transfers", Transfer)),
        "open_shares": sum(1 for b in bills for s in b.shares
                           if s.status != "paid"),
        "collected": {k: fmt_amount(v) for k, v in sorted(collected.items())},
    }


def home_page(store: Store, base: str) -> bytes:
    stats = stats_for(store)
    collected = " · ".join(f"{v} {k}" for k, v in stats["collected"].items()) \
        or "0 XLM"
    modules = [
        ("🧾", "Split bills", "/split",
         "Equal, weighted or explicit shares. Partial payments count, "
         "overpayments are recorded, the agent chases whoever still owes."),
        ("📄", "Invoices", "/invoices",
         "Bill a client with a SEP-7 link + QR. Draft → sent → paid, "
         "overdue flagged automatically from Horizon."),
        ("🎯", "Savings goals", "/goals",
         "One target, many contributors, one memo. Live progress and a "
         "contributor leaderboard reconciled on-chain."),
        ("💸", "Bulk payouts", "/payouts",
         "Plan payments to many recipients, export the plan, and watch "
         "each one get marked sent as it lands on Stellar."),
        ("🔐", "Escrow", "/escrow",
         "Lock funds in a Stellar claimable balance with a time "
         "predicate — release on schedule, reclaim if never claimed."),
        ("🌐", "Deposit / Withdraw", "/rails",
         "Multi-chain money rails: Stellar anchors (SEP-24/31), EVM, "
         "Solana and Bitcoin deposit QRs, withdrawal requests, and QRIS."),
    ]
    cards = "".join(f"""<div class="card"><div class="module-icon">{icon}</div>
<h3>{esc(name)}</h3><p class="muted small">{esc(text)}</p>
<a class="btn" href="{path}">Open module →</a></div>"""
                    for icon, name, path, text in modules)
    bills = store.all()[:3]
    recent = "".join(bill_card(b, base) for b in bills) or empty_state(
        "🧾", "No bills yet", "Create your first split bill and share the link.")
    body = f"""
<section class="hero"><span class="pill">Global group payments · Stellar testnet · SEP-7 · Horizon agent</span>
<h1>Group payments,<br><span class="grad">settled on Stellar.</span></h1>
<p>OrbitSplit turns “who already paid?” into an on-chain fact — for roommates
splitting rent and utilities, friends funding a group trip, freelancers invoicing
clients across borders, and remote teams paying contributors worldwide. Payers
pay directly from any Stellar wallet, in XLM, USDC, EURC, or any Stellar asset,
and the reconciliation agent matches every payment by asset + memo. No custodian,
ever.</p>
<div class="row"><a class="btn primary" href="/split">Create a split bill</a>
<a class="btn" href="/invoices">Send an invoice</a>
<a class="btn ghost" href="/api/stats">JSON API</a></div></section>
<section class="stats">
<div class="stat"><b>{stats['bills']}</b><span>split bills
({stats['bills_settled']} settled)</span></div>
<div class="stat"><b>{esc(collected)}</b><span>collected &amp; reconciled</span></div>
<div class="stat"><b>{stats['invoices_paid']}/{stats['invoices']}</b>
<span>invoices paid</span></div>
<div class="stat"><b>{stats['goals_reached']}/{stats['goals']}</b>
<span>goals reached</span></div>
<div class="stat"><b>{stats['payout_items_sent']}/{stats['payout_items']}</b>
<span>payouts sent</span></div>
<div class="stat"><b>{stats['open_shares']}</b><span>shares still open</span></div>
</section>
<h2>Modules</h2><section class="grid">{cards}</section>
<h2>Latest split bills</h2><section class="grid">{recent}</section>"""
    return layout(body, "/")


BILL_FORM = """<div class="card"><h2>New split bill</h2>
<form method="post" action="/create">
<label>Title</label><input name="title" placeholder="Rent + utilities — Toronto roommates" required>
<label>Receiver Stellar address</label>
<input name="receiver" placeholder="G..." required>
<label>Total amount</label><input name="total" placeholder="40" required>
<label>Participants — equal “Ava, Mateo”, weighted “Ava:2, Mateo:1, Yuki:1”,
or explicit “Ava=20, Mateo=10” (mixing works too)</label>
<input name="names" placeholder="Ava:2, Mateo:1, Yuki:1" required>
{asset}
<label>Deadline (optional)</label><input type="date" name="deadline">
<label>Note (optional)</label><input name="note" placeholder="Thanks all!">
<button class="primary">Create bill</button></form></div>"""


def split_page(store: Store, base: str) -> bytes:
    bills = store.all()
    cards = "".join(bill_card(b, base) for b in bills) or empty_state(
        "🧾", "No split bills yet",
        "Create one above — weighted shares, partial payments, and global Stellar assets included.")
    body = f"""<section class="hero"><h1>🧾 Split bills</h1>
<p>Weighted or explicit shares, partial payments, deadlines, and any Stellar asset — XLM, USDC, EURC, or a local-currency token with its issuer.
Share the public bill link with the group; the agent reconciles payments
from Horizon by memo.</p></section>
{BILL_FORM.format(asset=asset_fields())}
<h2>Your bills</h2><section class="grid">{cards}</section>"""
    return layout(body, "/split", "Split bills")


def bill_page(bill: Bill, base: str) -> bytes:
    rows = ""
    for s in bill.shares:
        uri = bill.share_uri(s)
        payments = "<br>".join(
            f'<span class="small muted">{money(p["amount"], bill.asset_code)} '
            f'{tx_link(p["tx_hash"])}</span>' for p in s.payments)
        rows += f"""<tr><td><div class="row">{avatar(s.name)}
<span><b>{esc(s.name)}</b>{f'<br><span class="small muted">weight {esc(s.weight)}</span>' if s.weight else ''}</span></div></td>
<td>{money(s.amount_dec, bill.asset_code)}<br>
<span class="small muted">paid {money(s.paid_dec, bill.asset_code)} ·
left {money(s.remaining, bill.asset_code)}
{f"· overpaid {money(s.overpaid, bill.asset_code)}" if s.overpaid else ""}</span></td>
<td><code>{esc(s.memo)}</code><br>{copy_btn(s.memo, "Copy memo")}</td>
<td>{badge(s.status)}<br>{payments}</td>
<td><div class="row"><a class="btn primary" href="{esc(uri)}">Pay</a>
{copy_btn(uri, "Copy pay link")}</div></td>
<td>{qr_svg(uri)}</td></tr>"""
    summary = summary_text(bill, base)
    body = f"""<section class="hero"><span class="pill">Public bill page — share it</span>
<h1>{esc(bill.title)}</h1>
<p>{money(bill.paid_total, bill.asset_code)} of {money(bill.total, bill.asset_code)}
collected ({bill.progress:.0f}%) · receiver <code>{esc(bill.receiver)}</code>
{f"· deadline {fmt_deadline(bill.deadline)}" if bill.deadline else ""}
{f"<br>{esc(bill.note)}" if bill.note else ""}</p>
<div class="row">{badge(bill.status_label())}{badge(bill.asset_code, "asset")}
{copy_btn(f"{base}/bill/{bill.id}", "Copy bill link")}
<a class="btn ghost" href="/bill/{bill.id}.csv">Export CSV</a>
<form method="post" action="/reconcile/{bill.id}" style="display:inline">
<button class="primary">🤖 Run agent: check Horizon</button></form></div>
{progress_bar(bill.progress, bill.is_overdue())}</section>
<div class="card"><table><tr><th>Who</th><th>Share</th><th>Memo</th>
<th>Status</th><th>Pay</th><th>QR</th></tr>{rows}</table></div>
<div class="card"><h3>📋 Group-chat summary</h3>
<pre class="summary">{esc(summary)}</pre>
{copy_btn(summary, "Copy summary")}</div>"""
    return layout(body, "/split", bill.title)


INVOICE_FORM = """<div class="card"><h2>New invoice</h2>
<form method="post" action="/invoices/create">
<label>Client</label><input name="client" placeholder="Northwind Studio" required>
<label>Description</label><input name="description"
placeholder="Freelance brand design — final delivery">
<label>Receiver Stellar address (you)</label>
<input name="receiver" placeholder="G..." required>
<label>Amount</label><input name="amount" placeholder="150" required>
{asset}
<label>Due date (optional)</label><input type="date" name="due_date">
<label><input type="checkbox" name="send" value="1" style="width:auto">
Mark as sent right away</label><br>
<button class="primary">Create invoice</button></form></div>"""


def invoices_page(store: Store, base: str) -> bytes:
    invoices = store.list("invoices", Invoice)
    cards = "".join(invoice_card(i, base) for i in invoices) or empty_state(
        "📄", "No invoices yet",
        "Create one, share the public link, and get marked paid automatically.")
    body = f"""<section class="hero"><h1>📄 Invoices</h1>
<p>Freelancers and small businesses: send a SEP-7 invoice link, the agent
marks it paid (or overdue) from Horizon — partial payments included.</p></section>
{INVOICE_FORM.format(asset=asset_fields())}
<h2>Your invoices</h2><section class="grid">{cards}</section>"""
    return layout(body, "/invoices", "Invoices")


def invoice_page(inv: Invoice, base: str) -> bytes:
    uri = inv.pay_uri()
    payments = "".join(
        f'<tr><td>{money(p["amount"], inv.asset_code)}</td>'
        f'<td><code>{short_addr(p.get("from") or "")}</code></td>'
        f'<td>{esc(p.get("created_at") or "")}</td><td>{tx_link(p["tx_hash"])}</td></tr>'
        for p in inv.payments) or \
        '<tr><td colspan="4" class="muted">No payments yet.</td></tr>'
    body = f"""<section class="hero"><span class="pill">Public invoice page</span>
<h1>{esc(inv.description or "Invoice")}</h1>
<p>For <b>{esc(inv.client)}</b> · {money(inv.paid_dec, inv.asset_code)} of
{money(inv.amount_dec, inv.asset_code)} received
{f"· due {fmt_deadline(inv.due_date)}" if inv.due_date else ""}<br>
Pay to <code>{esc(inv.receiver)}</code> with memo <code>{esc(inv.memo)}</code></p>
<div class="row">{badge(inv.status())}{badge(inv.asset_code, "asset")}
<a class="btn primary" href="{esc(uri)}">Pay invoice</a>
{copy_btn(uri, "Copy pay link")}{copy_btn(f"{base}/invoice/{inv.id}", "Copy page link")}
<form method="post" action="/invoices/{inv.id}/send" style="display:inline">
<button>Mark sent</button></form>
<form method="post" action="/invoices/{inv.id}/reconcile" style="display:inline">
<button class="primary">🤖 Check Horizon</button></form></div>
{progress_bar(inv.progress, inv.status() == "overdue")}</section>
<div class="card"><div class="spread"><div><h3>Scan to pay</h3>
<p class="muted small">Any Stellar wallet that speaks SEP-7.</p></div>
{qr_svg(uri)}</div></div>
<div class="card"><h3>Payments</h3><table>
<tr><th>Amount</th><th>From</th><th>When</th><th>Receipt</th></tr>
{payments}</table></div>"""
    return layout(body, "/invoices", inv.description or "Invoice")


GOAL_FORM = """<div class="card"><h2>New savings goal</h2>
<form method="post" action="/goals/create">
<label>Title</label><input name="title"
placeholder="Group trip fund — Lisbon" required>
<label>Receiver Stellar address (treasurer)</label>
<input name="receiver" placeholder="G..." required>
<label>Target amount</label><input name="target" placeholder="500" required>
{asset}
<label>Deadline (optional)</label><input type="date" name="deadline">
<button class="primary">Create goal</button></form></div>"""


def goals_page(store: Store, base: str) -> bytes:
    goals = store.list("goals", Goal)
    cards = "".join(goal_card(g, base) for g in goals) or empty_state(
        "🎯", "No goals yet",
        "Start a group trip fund, community savings target, or shared goal and share the link.")
    body = f"""<section class="hero"><h1>🎯 Savings goals</h1>
<p>Everyone contributes to one receiver with the goal memo; the agent sums
contributions and ranks contributors automatically.</p></section>
{GOAL_FORM.format(asset=asset_fields())}
<h2>Your goals</h2><section class="grid">{cards}</section>"""
    return layout(body, "/goals", "Goals")


def goal_page(goal: Goal, base: str) -> bytes:
    uri = goal.contribute_uri()
    contributors = "".join(
        f'<tr><td><code>{esc(c["from"])}</code></td>'
        f'<td>{money(c["amount"], goal.asset_code)}</td><td>{c["count"]}x</td></tr>'
        for c in goal.contributors()) or \
        '<tr><td colspan="3" class="muted">No contributions yet — be the first.</td></tr>'
    summary = goal_summary(goal, base)
    body = f"""<section class="hero"><span class="pill">Public goal page — share it</span>
<h1>{esc(goal.title)}</h1>
<p>{money(goal.collected, goal.asset_code)} of {money(goal.target_dec, goal.asset_code)}
({goal.progress:.0f}%) · treasurer <code>{esc(goal.receiver)}</code> ·
memo <code>{esc(goal.memo)}</code>
{f"· deadline {fmt_deadline(goal.deadline)}" if goal.deadline else ""}</p>
<div class="row">{badge(goal.status())}{badge(goal.asset_code, "asset")}
<a class="btn primary" href="{esc(uri)}">Contribute</a>
{copy_btn(uri, "Copy pay link")}{copy_btn(f"{base}/goal/{goal.id}", "Copy page link")}
<form method="post" action="/goals/{goal.id}/reconcile" style="display:inline">
<button class="primary">🤖 Check Horizon</button></form></div>
{progress_bar(goal.progress, goal.is_overdue())}</section>
<div class="card"><div class="spread"><div><h3>Scan to contribute</h3>
<p class="muted small">Amount prefilled with what is still needed;
edit it in your wallet to give a different amount.</p></div>
{qr_svg(uri)}</div></div>
<div class="card"><h3>Contributors</h3><table>
<tr><th>From</th><th>Total</th><th>Payments</th></tr>{contributors}</table></div>
<div class="card"><h3>📋 Group-chat summary</h3>
<pre class="summary">{esc(summary)}</pre>{copy_btn(summary, "Copy summary")}</div>"""
    return layout(body, "/goals", goal.title)


PAYOUT_FORM = """<div class="card"><h2>New bulk payout plan</h2>
<form method="post" action="/payouts/create">
<label>Title</label><input name="title" placeholder="Global contributor payouts" required>
<label>Sender Stellar address (payouts come from here)</label>
<input name="sender" placeholder="G..." required>
<label>Recipients — one per line: Name, G...address, amount</label>
<textarea name="items" placeholder="Ava, G..., 25&#10;Mateo, G..., 25" required></textarea>
{asset}
<button class="primary">Create payout plan</button></form></div>"""


def payouts_page(store: Store, base: str) -> bytes:
    payouts = store.list("payouts", Payout)
    cards = "".join(payout_card(p, base) for p in payouts) or empty_state(
        "💸", "No payout plans yet",
        "Plan a batch, pay from your wallet, and watch items flip to sent.")
    body = f"""<section class="hero"><h1>💸 Bulk payouts</h1>
<p>Pay a distributed team, creator community, or prize winners across borders. Each recipient gets a memo;
the agent marks items sent when the payment lands on Horizon.</p></section>
{PAYOUT_FORM.format(asset=asset_fields())}
<h2>Your payout plans</h2><section class="grid">{cards}</section>"""
    return layout(body, "/payouts", "Payouts")


def payout_page(payout: Payout, base: str) -> bytes:
    rows = ""
    for item in payout.items:
        uri = payout.item_uri(item)
        rows += f"""<tr><td><div class="row">{avatar(item.name)}
<b>{esc(item.name)}</b></div></td>
<td><code>{short_addr(item.destination)}</code></td>
<td>{money(item.amount_dec, payout.asset_code)}<br>
<span class="small muted">sent {money(item.paid_dec, payout.asset_code)}</span></td>
<td><code>{esc(item.memo)}</code></td><td>{badge(item.status)}<br>
{tx_link(item.tx_hash)}</td>
<td><div class="row"><a class="btn primary" href="{esc(uri)}">Pay</a>
{copy_btn(uri, "Copy link")}</div></td></tr>"""
    body = f"""<section class="hero"><h1>{esc(payout.title)}</h1>
<p>{money(payout.sent_total, payout.asset_code)} of
{money(payout.total, payout.asset_code)} sent ({payout.progress:.0f}%) ·
from <code>{esc(payout.sender)}</code> · estimated network fee
{fmt_amount(payout.fee_estimate_xlm)} XLM for {len(payout.items)} payments</p>
<div class="row">{badge("done" if payout.done else "open")}
{badge(payout.asset_code, "asset")}
{copy_btn(f"{base}/payout/{payout.id}", "Copy page link")}
<a class="btn ghost" href="/payout/{payout.id}.csv">Export CSV plan</a>
<form method="post" action="/payouts/{payout.id}/reconcile" style="display:inline">
<button class="primary">🤖 Check Horizon</button></form></div>
{progress_bar(payout.progress)}</section>
<div class="card"><table><tr><th>Recipient</th><th>Destination</th>
<th>Amount</th><th>Memo</th><th>Status</th><th>Pay</th></tr>{rows}</table>
<p class="small muted">Pay each recipient from the sender wallet (SEP-7 links
prefill destination, amount and memo), or batch them into one transaction —
either way the agent detects the payments by memo.</p></div>"""
    return layout(body, "/payouts", payout.title)


ESCROW_FORM = """<div class="card"><h2>Plan an escrow</h2>
<form method="post" action="/escrows/create">
<label>Title</label><input name="title"
placeholder="Milestone deposit — cross-border design project" required>
<label>Sender address</label><input name="sender" placeholder="G..." required>
<label>Claimant address (who can claim)</label>
<input name="claimant" placeholder="G..." required>
<label>Amount</label><input name="amount" placeholder="50" required>
{asset}
<label>Claimable after</label>
<input type="datetime-local" name="unlock_at" required>
<label>Sender can reclaim after (optional)</label>
<input type="datetime-local" name="reclaim_at">
<button class="primary">Save escrow plan</button></form></div>"""


def escrow_page(store: Store, base: str) -> bytes:
    escrows = store.list("escrows", Escrow)
    cards = "".join(escrow_card(e) for e in escrows) or empty_state(
        "🔐", "No escrows yet",
        "Plan one above; lock it on-chain from your wallet or the demo script.")
    body = f"""<section class="hero"><h1>🔐 Escrow, the Stellar way</h1>
<p>“Hold the money until the condition is met” — without trusting a
middleman. OrbitSplit escrow uses <b>claimable balances</b>: the sender
locks funds on-chain with time predicates, so the claimant can only claim
after the unlock time and the sender can reclaim later if it is never
claimed. OrbitSplit records the terms; the ledger enforces them.</p></section>
<div class="grid">
<div class="card"><div class="module-icon">1️⃣</div><h3>Lock</h3>
<p class="muted small">Sender creates a claimable balance naming the
claimant with predicate <code>NOT(before unlock)</code>, plus themselves
with a later reclaim predicate.</p></div>
<div class="card"><div class="module-icon">2️⃣</div><h3>Wait</h3>
<p class="muted small">Nobody — not OrbitSplit, not the sender — can move
the funds before the unlock time. The balance is public on Horizon.</p></div>
<div class="card"><div class="module-icon">3️⃣</div><h3>Claim or reclaim</h3>
<p class="muted small">After unlock the claimant claims with one
transaction. If they never do, the sender reclaims after the reclaim
time.</p></div></div>
{ESCROW_FORM.format(asset=asset_fields())}
<p class="muted small">Signing stays in your wallet — OrbitSplit never asks
for a secret key. <code>demo_v2.py</code> in the repo runs a real testnet
escrow end to end (lock → wait → claim) with throwaway Friendbot accounts.</p>
<h2>Escrow records</h2><section class="grid">{cards}</section>"""
    return layout(body, "/escrow", "Escrow")



# --------------------------------------------------------------------------
# Money rails: multi-chain deposit / withdrawal + QRIS
# --------------------------------------------------------------------------

_ANCHOR_CACHE: dict = {}


def _anchor_card() -> str:
    """Live SEP-24 anchor discovery (cached; page still renders offline)."""
    if "data" not in _ANCHOR_CACHE:
        try:
            _ANCHOR_CACHE["data"] = anchor_discovery()
        except Exception as exc:  # offline demo: say so, don't break page
            _ANCHOR_CACHE["data"] = {"error": str(exc)}
    data = _ANCHOR_CACHE["data"]
    if "error" in data:
        return f"""<div class="card"><h3>⚓ Stellar anchor (SEP-24 / SEP-31)</h3>
<p class="muted small">Anchor discovery unavailable right now
({esc(data['error'])}). The test anchor at testanchor.stellar.org normally
advertises SEP-6/12/24/31/38 endpoints with deposit/withdraw for SRT, USDC
and XLM.</p></div>"""
    steps = "".join(f"<li>{esc(s)}</li>" for s in data["how_it_works"])
    return f"""<div class="card"><h3>⚓ Stellar anchor — fiat on/off-ramp
(SEP-24 / SEP-31)</h3>
<p class="muted small">Discovered live from
<code>{esc(data['anchor'])}/.well-known/stellar.toml</code>:
deposit assets <b>{esc(', '.join(data['sep24_deposit_assets']))}</b>,
withdraw assets <b>{esc(', '.join(data['sep24_withdraw_assets']))}</b>,
anchor fee {'enabled' if data['fee_enabled'] else 'disabled'} on testnet.</p>
<ul class="muted small">{steps}</ul>
<p class="small">Interactive deposit:
<code>{esc(data['interactive_deposit_url'])}</code><br>
Interactive withdraw:
<code>{esc(data['interactive_withdraw_url'])}</code></p>
<p class="muted small">Your wallet signs the SEP-10 challenge; OrbitSplit
never holds your secret key or your funds.</p></div>"""


def _chain_options(selected: str = "stellar") -> str:
    opts = "".join(
        f'<option value="{cid}"{" selected" if cid == selected else ""}>'
        f'{esc(info["name"])} ({esc(info["network"])})</option>'
        for cid, info in CHAINS.items())
    return opts + '<option value="qris">QRIS — Indonesia (demo payload)</option>'


def transfer_card(t: Transfer) -> str:
    chain_name = "QRIS" if t.chain == "qris" else CHAINS[t.chain]["name"]
    return f"""<div class="card"><div class="spread">
<h3><a href="/transfer/{t.id}">{esc(t.kind.title())} · {esc(chain_name)}</a></h3>
{badge(t.status)}</div>
<p><b>{money(t.amount, t.asset)}</b>
{f'· <code>{short_addr(t.address)}</code>' if t.address else ''}
{f'· memo <code>{esc(t.memo)}</code>' if t.memo else ''}</p>
<div class="row">{qr_svg(t.uri)}
<span class="small muted">Scan with a {esc(chain_name)} wallet app.<br>
{copy_btn(t.uri, "Copy payment URI")}</span></div></div>"""


def rails_page(store: Store, base: str) -> bytes:
    transfers = store.list("transfers", Transfer)
    cards = "".join(transfer_card(t) for t in transfers) or empty_state(
        "🌐", "No transfers yet",
        "Create a deposit or withdrawal request above — any chain, or QRIS.")
    chain_cards = "".join(f"""<div class="card"><h3>{esc(info['name'])}
<span class="badge asset">{esc(info['symbol'])}</span></h3>
<p class="muted small">{esc(info['network'])} · assets:
{esc(', '.join(chain_info(cid)['assets']))}<br>{esc(info['note'])}</p></div>"""
                          for cid, info in CHAINS.items())
    body = f"""<section class="hero"><h1>🌐 Deposit / Withdraw — every rail</h1>
<p>Group payments settle on Stellar, but people hold money everywhere.
Generate a validated deposit address + QR per chain (Stellar, Ethereum,
Base, Polygon, BNB Chain, Arbitrum, Solana, Bitcoin), plan withdrawals
with status tracking, on/off-ramp fiat through Stellar anchors
(SEP-24/31), or take a local QRIS payment in Indonesia. OrbitSplit never
custodies funds on any chain and does not operate a bridge — cross-chain
moves go through an anchor/bridge you choose, and every instruction says
so.</p></section>
<div class="grid">
<div class="card"><h2>New transfer</h2>
<form method="post" action="/transfers/create">
<label>Kind</label><select name="kind">
<option value="deposit">Deposit (pay in)</option>
<option value="withdrawal">Withdrawal (pay out)</option></select>
<label>Chain / rail</label><select name="chain">{_chain_options()}</select>
<label>Asset (blank = chain native; QRIS = IDR)</label>
<input name="asset" placeholder="USDC">
<label>Amount</label><input name="amount" placeholder="25" required>
<label>Address (deposit address, or withdrawal destination;
leave blank for QRIS)</label>
<input name="address" placeholder="G... / 0x... / bc1...">
<label>Memo / reference (optional)</label>
<input name="memo" placeholder="os-bill-123">
<label>QRIS merchant name (QRIS only)</label>
<input name="merchant_name" placeholder="OrbitSplit Demo">
<label>QRIS city (QRIS only)</label>
<input name="city" placeholder="Jakarta">
<button class="primary">Create transfer</button></form>
<p class="muted small">Addresses are checksum-validated per chain
(EIP-55, base58, bech32, StrKey) before a QR is issued — a typo'd address
is rejected, not encoded.</p></div>
{_anchor_card()}
<div class="card"><h3>🇮🇩 QRIS — local pay-in (Indonesia)</h3>
<p class="muted small">QRIS is Indonesia's national QR standard: one code,
every banking app and e-wallet. OrbitSplit generates spec-shaped EMVCo
payloads (dynamic amount, bill reference, valid CRC) you can preview
below.</p>
<p class="small">⚠️ {esc(QRIS_DEMO_WARNING)}</p></div>
</div>
<h2>Supported chains</h2><section class="grid">{chain_cards}</section>
<h2>Your transfers</h2><section class="grid">{cards}</section>"""
    return layout(body, "/rails", "Deposit / Withdraw")


def transfer_page(t: Transfer, base: str) -> bytes:
    chain_name = "QRIS" if t.chain == "qris" else CHAINS[t.chain]["name"]
    history = "".join(
        f"<tr><td>{esc(h['status'])}</td><td class='muted small'>"
        f"{esc(h.get('detail', ''))}</td></tr>" for h in t.history)
    warnings = ""
    if t.chain == "qris":
        warnings = f"<p class='small'>⚠️ {esc(QRIS_DEMO_WARNING)}</p>"
    elif t.address:
        try:
            inst = deposit_instruction(t.chain, t.address, t.amount,
                                       t.asset, t.memo)
            warnings = "".join(f"<p class='small'>⚠️ {esc(w)}</p>"
                               for w in inst["warnings"])
        except ValueError:
            warnings = ""
    body = f"""<section class="hero"><h1>{esc(t.kind.title())} ·
{esc(chain_name)}</h1>
<p><b>{money(t.amount, t.asset)}</b> {badge(t.status)}
{f'· address <code>{esc(t.address)}</code>' if t.address else ''}
{f'· memo <code>{esc(t.memo)}</code>' if t.memo else ''}</p>
<div class="row">{qr_svg(t.uri)}
<span>{copy_btn(t.uri, "Copy payment URI")}
{f' {copy_btn(t.address, "Copy address")}' if t.address else ''}<br>
<span class="small muted"><code>{esc(t.uri)}</code></span></span></div>
{warnings}
<form method="post" action="/transfers/{t.id}/advance" class="row">
<select name="status" style="width:auto">
<option value="awaiting">awaiting</option><option value="sent">sent</option>
<option value="confirmed">confirmed</option></select>
<input name="tx_hash" placeholder="tx hash (optional)" style="width:auto">
<button class="primary">Update status</button></form></section>
<div class="card"><h3>History</h3>
<table><tr><th>Status</th><th>Detail</th></tr>{history}</table>
{f'<p class="muted small">{esc(t.note)}</p>' if t.note else ''}</div>"""
    return layout(body, "/rails", f"{t.kind} {chain_name}")


# --------------------------------------------------------------------------
# HTTP handler + JSON API
# --------------------------------------------------------------------------

def make_handler(store: Store):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            pass

        @property
        def base(self) -> str:
            host = self.headers.get("Host", "localhost:8765")
            return f"http://{host}"

        def send_bytes(self, data: bytes, content_type: str,
                       status: int = 200, filename: str | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if filename:
                self.send_header("Content-Disposition",
                                 f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(data)

        def send_html(self, data: bytes, status: int = 200):
            self.send_bytes(data, "text/html; charset=utf-8", status)

        def send_json(self, payload, status: int = 200):
            self.send_bytes(json.dumps(payload, indent=2).encode(),
                            "application/json", status)

        def redirect(self, location: str):
            self.send_response(303)
            self.send_header("Location", location)
            self.end_headers()

        def error_page(self, message: str, status: int = 400):
            body = (f'<section class="hero"><h1>⚠️ {esc(message)}</h1>'
                    f'<p><a href="/">← Back to OrbitSplit</a></p></section>')
            self.send_html(layout(body), status)

        # -- GET -------------------------------------------------------
        def do_GET(self):
            path = urlparse(self.path).path.rstrip("/") or "/"
            try:
                if path == "/":
                    return self.send_html(home_page(store, self.base))
                if path == "/split":
                    return self.send_html(split_page(store, self.base))
                if path == "/invoices":
                    return self.send_html(invoices_page(store, self.base))
                if path == "/goals":
                    return self.send_html(goals_page(store, self.base))
                if path == "/payouts":
                    return self.send_html(payouts_page(store, self.base))
                if path == "/escrow":
                    return self.send_html(escrow_page(store, self.base))
                if path == "/rails":
                    return self.send_html(rails_page(store, self.base))
                if path.startswith("/transfer/"):
                    record = store.fetch("transfers", path[len("/transfer/"):],
                                         Transfer)
                    if record is None:
                        return self.error_page("Not found", 404)
                    return self.send_html(transfer_page(record, self.base))
                if path.startswith("/api/"):
                    return self.api_get(path)
                for prefix, table, cls, render in (
                        ("/bill/", "bills", Bill, bill_page),
                        ("/invoice/", "invoices", Invoice, invoice_page),
                        ("/goal/", "goals", Goal, goal_page),
                        ("/payout/", "payouts", Payout, payout_page)):
                    if path.startswith(prefix):
                        ident = path[len(prefix):]
                        if ident.endswith(".csv"):
                            return self.csv_export(table, ident[:-4])
                        record = store.fetch(table, ident, cls)
                        if record is None:
                            return self.error_page("Not found", 404)
                        return self.send_html(render(record, self.base))
                return self.error_page("Not found", 404)
            except Exception as exc:  # keep the hub up, show the reason
                return self.error_page(str(exc), 500)

        def csv_export(self, table: str, ident: str):
            if table == "bills":
                bill = store.get(ident)
                if bill is None:
                    return self.error_page("Bill not found", 404)
                return self.send_bytes(bill_csv(bill).encode(),
                                       "text/csv", filename=f"bill-{ident}.csv")
            if table == "payouts":
                payout = store.fetch("payouts", ident, Payout)
                if payout is None:
                    return self.error_page("Payout not found", 404)
                return self.send_bytes(payout_csv(payout).encode(),
                                       "text/csv",
                                       filename=f"payout-{ident}.csv")
            return self.error_page("CSV export not available here", 404)

        def api_get(self, path: str):
            parts = [p for p in path.split("/") if p]  # ['api', ...]
            if parts == ["api", "stats"]:
                return self.send_json(stats_for(store))
            if parts == ["api", "rails"]:
                return self.send_json({
                    "chains": [chain_info(cid) for cid in CHAINS],
                    "qris": {"currency": "IDR", "warning": QRIS_DEMO_WARNING},
                    "anchor": _ANCHOR_CACHE.get("data") or
                    "GET /rails to discover the Stellar test anchor",
                })
            collections = {
                "bills": ("bills", Bill), "invoices": ("invoices", Invoice),
                "goals": ("goals", Goal), "payouts": ("payouts", Payout),
                "escrows": ("escrows", Escrow),
                "transfers": ("transfers", Transfer),
            }
            if len(parts) >= 2 and parts[1] in collections:
                table, cls = collections[parts[1]]
                if len(parts) == 2:
                    return self.send_json(
                        [r.to_dict(self.base) for r in store.list(table, cls)])
                record = store.fetch(table, parts[2], cls)
                if record is None:
                    return self.send_json({"error": "not found"}, 404)
                return self.send_json(record.to_dict(self.base))
            return self.send_json({"error": "unknown API route"}, 404)

        # -- POST ------------------------------------------------------
        def read_form(self) -> dict:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode()
            return {k: v[0] for k, v in parse_qs(raw).items()}

        def read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(length).decode() or "{}")

        def do_POST(self):
            path = urlparse(self.path).path.rstrip("/") or "/"
            try:
                if path.startswith("/api/"):
                    return self.api_post(path)
                form = self.read_form()
                asset = {"asset_code": form.get("asset_code", "XLM"),
                         "asset_issuer": form.get("asset_issuer") or None}
                if path == "/create":
                    bill = create_bill(
                        store, form["title"], form["receiver"], form["total"],
                        form["names"], deadline=form.get("deadline") or None,
                        note=form.get("note", ""), **asset)
                    return self.redirect(f"/bill/{bill.id}")
                if path.startswith("/reconcile/"):
                    bill = store.get(path.rsplit("/", 1)[1])
                    if bill:
                        reconcile(store, bill)
                        return self.redirect(f"/bill/{bill.id}")
                if path == "/invoices/create":
                    inv = create_invoice(
                        store, form["client"], form.get("description", ""),
                        form["receiver"], form["amount"],
                        due_date=form.get("due_date") or None,
                        send=form.get("send") == "1", **asset)
                    return self.redirect(f"/invoice/{inv.id}")
                if path == "/goals/create":
                    goal = create_goal(
                        store, form["title"], form["receiver"], form["target"],
                        deadline=form.get("deadline") or None, **asset)
                    return self.redirect(f"/goal/{goal.id}")
                if path == "/payouts/create":
                    payout = create_payout(store, form["title"],
                                           form["sender"], form["items"],
                                           **asset)
                    return self.redirect(f"/payout/{payout.id}")
                if path == "/escrows/create":
                    create_escrow_record(
                        store, form["title"], form["sender"],
                        form["claimant"], form["amount"], form["unlock_at"],
                        reclaim_at=form.get("reclaim_at") or None, **asset)
                    return self.redirect("/escrow")
                if path == "/transfers/create":
                    transfer = create_transfer(
                        store, form["kind"], form["chain"], form["amount"],
                        address=form.get("address", ""),
                        asset=form.get("asset") or None,
                        memo=form.get("memo", ""),
                        merchant_name=form.get("merchant_name", ""),
                        city=form.get("city", ""))
                    return self.redirect(f"/transfer/{transfer.id}")
                if path.startswith("/transfers/") and \
                        path.endswith("/advance"):
                    transfer = store.fetch(
                        "transfers", path.split("/")[2], Transfer)
                    if transfer is None:
                        return self.error_page("Not found", 404)
                    advance_transfer(store, transfer, form["status"],
                                     form.get("tx_hash", ""))
                    return self.redirect(f"/transfer/{transfer.id}")
                parts = [p for p in path.split("/") if p]
                if len(parts) == 3 and parts[2] in ("reconcile", "send"):
                    return self.record_action(parts)
                return self.error_page("Not found", 404)
            except (KeyError, ValueError) as exc:
                return self.error_page(str(exc), 400)
            except Exception as exc:
                return self.error_page(str(exc), 500)

        def record_action(self, parts):
            kind, ident, action = parts
            if kind == "invoices":
                inv = store.fetch("invoices", ident, Invoice)
                if inv is None:
                    return self.error_page("Invoice not found", 404)
                if action == "send":
                    inv.state = "sent"
                    store.put("invoices", inv)
                else:
                    reconcile_invoice(store, inv)
                return self.redirect(f"/invoice/{ident}")
            if kind == "goals" and action == "reconcile":
                goal = store.fetch("goals", ident, Goal)
                if goal is None:
                    return self.error_page("Goal not found", 404)
                reconcile_goal(store, goal)
                return self.redirect(f"/goal/{ident}")
            if kind == "payouts" and action == "reconcile":
                payout = store.fetch("payouts", ident, Payout)
                if payout is None:
                    return self.error_page("Payout not found", 404)
                reconcile_payout(store, payout)
                return self.redirect(f"/payout/{ident}")
            return self.error_page("Not found", 404)

        def api_post(self, path: str):
            try:
                data = self.read_json()
            except (ValueError, UnicodeDecodeError):
                return self.send_json({"error": "body must be JSON"}, 400)
            parts = [p for p in path.split("/") if p]
            try:
                if parts == ["api", "bills"]:
                    bill = create_bill(
                        store, data["title"], data["receiver"], data["total"],
                        data["participants"],
                        asset_code=data.get("asset_code", "XLM"),
                        asset_issuer=data.get("asset_issuer"),
                        deadline=data.get("deadline"),
                        note=data.get("note", ""))
                    return self.send_json(bill.to_dict(self.base), 201)
                if parts == ["api", "invoices"]:
                    inv = create_invoice(
                        store, data["client"], data.get("description", ""),
                        data["receiver"], data["amount"],
                        asset_code=data.get("asset_code", "XLM"),
                        asset_issuer=data.get("asset_issuer"),
                        due_date=data.get("due_date"),
                        send=bool(data.get("send")))
                    return self.send_json(inv.to_dict(self.base), 201)
                if parts == ["api", "goals"]:
                    goal = create_goal(
                        store, data["title"], data["receiver"], data["target"],
                        asset_code=data.get("asset_code", "XLM"),
                        asset_issuer=data.get("asset_issuer"),
                        deadline=data.get("deadline"))
                    return self.send_json(goal.to_dict(self.base), 201)
                if parts == ["api", "payouts"]:
                    payout = create_payout(
                        store, data["title"], data["sender"], data["items"],
                        asset_code=data.get("asset_code", "XLM"),
                        asset_issuer=data.get("asset_issuer"))
                    return self.send_json(payout.to_dict(self.base), 201)
                if parts == ["api", "escrows"]:
                    escrow = create_escrow_record(
                        store, data["title"], data["sender"], data["claimant"],
                        data["amount"], data["unlock_at"],
                        asset_code=data.get("asset_code", "XLM"),
                        asset_issuer=data.get("asset_issuer"),
                        reclaim_at=data.get("reclaim_at"))
                    return self.send_json(escrow.to_dict(self.base), 201)
                if parts == ["api", "transfers"]:
                    transfer = create_transfer(
                        store, data["kind"], data["chain"], data["amount"],
                        address=data.get("address", ""),
                        asset=data.get("asset"), memo=data.get("memo", ""),
                        note=data.get("note", ""),
                        merchant_name=data.get("merchant_name", ""),
                        city=data.get("city", ""))
                    return self.send_json(transfer.to_dict(self.base), 201)
                if len(parts) == 4 and parts[1] == "transfers" and \
                        parts[3] == "advance":
                    transfer = store.fetch("transfers", parts[2], Transfer)
                    if transfer is None:
                        return self.send_json({"error": "not found"}, 404)
                    advance_transfer(store, transfer, data["status"],
                                     data.get("tx_hash", ""))
                    return self.send_json(transfer.to_dict(self.base))
                if len(parts) == 4 and parts[3] == "reconcile":
                    return self.api_reconcile(parts[1], parts[2])
                return self.send_json({"error": "unknown API route"}, 404)
            except KeyError as exc:
                return self.send_json(
                    {"error": f"missing field: {exc.args[0]}"}, 400)
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)

        def api_reconcile(self, kind: str, ident: str):
            if kind == "bills":
                bill = store.get(ident)
                if bill is None:
                    return self.send_json({"error": "not found"}, 404)
                changed = reconcile(store, bill)
                return self.send_json({
                    "changed": [s.name for s in changed],
                    "bill": bill.to_dict(self.base)})
            table_cls = {"invoices": ("invoices", Invoice, reconcile_invoice),
                         "goals": ("goals", Goal, reconcile_goal),
                         "payouts": ("payouts", Payout, reconcile_payout)}
            if kind not in table_cls:
                return self.send_json({"error": "unknown API route"}, 404)
            table, cls, fn = table_cls[kind]
            record = store.fetch(table, ident, cls)
            if record is None:
                return self.send_json({"error": "not found"}, 404)
            result = fn(store, record)
            changed = [i.name for i in result] if isinstance(result, list) \
                else bool(result)
            return self.send_json({"changed": changed,
                                   kind[:-1]: record.to_dict(self.base)})

    return Handler


def create_server(host: str, port: int, store: Store) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(store))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    store = Store(os.environ.get("ORBITSPLIT_DB", "orbitsplit.db"))
    print(f"OrbitSplit hub on http://localhost:{port}")
    create_server("", port, store).serve_forever()
