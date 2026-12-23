"""OrbitSplit web dashboard (stdlib only). Run: python app.py -> :8765"""
from __future__ import annotations

import html
import io
import os
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import segno

from orbitsplit import Store, create_bill, reconcile, sep7_pay_uri

STORE = Store(os.environ.get("ORBITSPLIT_DB", "orbitsplit.db"))
CSS = """body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;
padding:0 1rem;background:#0b1020;color:#e8ecf8}a{color:#7dd3fc}
.card{background:#151c33;border-radius:14px;padding:1rem 1.2rem;margin:1rem 0}
.bar{background:#26304f;border-radius:8px;height:14px;overflow:hidden}
.fill{background:#34d399;height:100%}table{width:100%;border-collapse:collapse}
td,th{padding:.45rem .3rem;border-bottom:1px solid #26304f;text-align:left}
.paid{color:#34d399}.pending{color:#fbbf24}input,button{padding:.55rem;
border-radius:8px;border:1px solid #33406b;background:#0f1630;color:#e8ecf8}
button{background:#2563eb;cursor:pointer}code{word-break:break-all}
.qr{background:#fff;padding:6px;border-radius:8px;display:inline-block}"""


def page(body: str) -> bytes:
    return (f"<!doctype html><meta charset=utf-8><title>OrbitSplit</title>"
            f"<style>{CSS}</style><h1>🛰️ OrbitSplit</h1>"
            f"<p>Split bills, settled on Stellar testnet. The agent watches "
            f"Horizon and marks shares paid by memo — no custodian.</p>"
            f"{body}").encode()


def bill_html(bill) -> str:
    rows = ""
    for s in bill.shares:
        uri = sep7_pay_uri(bill.receiver, Decimal(s.amount), s.memo)
        buf = io.BytesIO()
        segno.make(uri, error="m").save(buf, kind="svg", scale=3)
        qr = buf.getvalue().decode()
        receipt = (f'<a href="https://stellar.expert/explorer/testnet/tx/'
                   f'{s.tx_hash}">receipt ↗</a>' if s.tx_hash else
                   f'<a href="{html.escape(uri)}">pay link</a>')
        rows += (f"<tr><td>{html.escape(s.name)}</td><td>{s.amount} XLM</td>"
                 f"<td><code>{s.memo}</code></td>"
                 f'<td class="{s.status}">{s.status}</td>'
                 f"<td>{receipt}</td>"
                 f'<td><span class="qr">{qr}</span></td></tr>')
    return f"""<div class="card"><h2>{html.escape(bill.title)}</h2>
<p>Receiver <code>{bill.receiver}</code> · total {bill.total} XLM ·
{bill.paid_total} paid ({bill.progress:.0f}%)
{'· ✅ settled' if bill.settled else ''}</p>
<div class="bar"><div class="fill" style="width:{bill.progress:.0f}%"></div></div>
<table><tr><th>Who</th><th>Share</th><th>Memo</th><th>Status</th><th></th><th>QR</th></tr>
{rows}</table>
<form method="post" action="/reconcile/{bill.id}">
<button>🤖 Run agent: check Horizon now</button></form></div>"""


FORM = """<div class="card"><h2>New split bill</h2>
<form method="post" action="/create">
<p><input name="title" placeholder="Title e.g. Dinner in Sukabumi" size="40" required></p>
<p><input name="receiver" placeholder="Receiver Stellar address G..." size="58" required></p>
<p><input name="total" placeholder="Total XLM e.g. 30" required>
<input name="names" placeholder="Names, comma separated" size="40" required></p>
<button>Create bill</button></form></div>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def send_page(self, body: str):
        data = page(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        bills = "".join(bill_html(b) for b in STORE.all())
        self.send_page(FORM + (bills or "<p>No bills yet.</p>"))

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode())
        path = urlparse(self.path).path
        try:
            if path == "/create":
                names = [n.strip() for n in form["names"][0].split(",") if n.strip()]
                create_bill(STORE, form["title"][0], form["receiver"][0].strip(),
                            Decimal(form["total"][0]), names)
            elif path.startswith("/reconcile/"):
                bill = STORE.get(path.rsplit("/", 1)[1])
                if bill:
                    reconcile(STORE, bill)
        except (KeyError, ValueError, InvalidOperation) as e:
            self.send_page(f"<p>⚠️ {html.escape(str(e))}</p>" + FORM)
            return
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    print(f"OrbitSplit on http://localhost:{port}")
    ThreadingHTTPServer(("", port), Handler).serve_forever()
