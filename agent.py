"""OrbitSplit agent: watch Horizon and reconcile every open bill.

Usage: python agent.py [--once] [--interval 15]
Prints a reminder line for every share still pending after each sweep —
the nagging friend, automated.
"""
import argparse
import time

from orbitsplit import Store, reconcile


def sweep(store: Store) -> None:
    for bill in store.all():
        if bill.settled:
            continue
        for share in reconcile(store, bill):
            print(f"✅ {bill.title}: {share.name} paid {share.amount} XLM "
                  f"tx={share.tx_hash}")
        for share in bill.shares:
            if share.status == "pending":
                print(f"⏳ {bill.title}: {share.name} still owes "
                      f"{share.amount} XLM (memo {share.memo})")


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
