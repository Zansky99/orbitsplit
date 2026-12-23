"""OrbitSplit agent: watch Horizon and reconcile every open record —
split bills, invoices, savings goals and payout plans — then print
escalating reminders for whoever still owes.

Usage: python agent.py [--once] [--interval 15] [--db orbitsplit.db]
The nagging friend, automated.
"""
import argparse
import time

from modules import (Goal, Invoice, Payout, invoice_reminder, reconcile_goal,
                     reconcile_invoice, reconcile_payout)
from orbitsplit import Store, fmt_amount, reconcile, reminder_lines


def sweep(store: Store) -> None:
    for bill in store.all():
        if bill.settled:
            continue
        for share in reconcile(store, bill):
            print(f"💸 {bill.title}: {share.name} now {share.status} "
                  f"({fmt_amount(share.paid_dec)}/{fmt_amount(share.amount_dec)} "
                  f"{bill.asset_code}) tx={share.tx_hash}")
        for line in reminder_lines(bill):
            print(line)

    for invoice in store.list("invoices", Invoice):
        if invoice.status() == "paid":
            continue
        if reconcile_invoice(store, invoice):
            print(f"💸 Invoice {invoice.id}: {invoice.client} now "
                  f"{invoice.status()} "
                  f"({fmt_amount(invoice.paid_dec)}/"
                  f"{fmt_amount(invoice.amount_dec)} {invoice.asset_code})")
        line = invoice_reminder(invoice)
        if line:
            print(line)

    for goal in store.list("goals", Goal):
        if goal.reached:
            continue
        if reconcile_goal(store, goal):
            print(f"🎯 {goal.title}: {fmt_amount(goal.collected)}/"
                  f"{fmt_amount(goal.target_dec)} {goal.asset_code} "
                  f"({goal.progress:.0f}%)")
        if goal.is_overdue():
            print(f"🔥 Goal overdue — {goal.title} still needs "
                  f"{fmt_amount(goal.remaining)} {goal.asset_code} "
                  f"(memo {goal.memo})")

    for payout in store.list("payouts", Payout):
        if payout.done:
            continue
        for item in reconcile_payout(store, payout):
            print(f"✅ {payout.title}: {item.name} {item.status} "
                  f"{fmt_amount(item.paid_dec)} {payout.asset_code} "
                  f"tx={item.tx_hash}")
        for item in payout.items:
            if item.status != "sent":
                print(f"⏳ {payout.title}: {item.name} still waiting for "
                      f"{fmt_amount(item.remaining)} {payout.asset_code} "
                      f"(memo {item.memo})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=int, default=15)
    ap.add_argument("--db", default="orbitsplit.db")
    args = ap.parse_args()
    store = Store(args.db)
    while True:
        sweep(store)
        if args.once:
            break
        time.sleep(args.interval)
