"""End-to-end testnet demo: fund throwaway accounts via Friendbot, create a
split bill, pay two of three shares on Stellar testnet, let the agent
reconcile, and print the verifiable transaction hashes.

Uses ONLY freshly generated testnet keypairs. Never put a real secret here.
Run: python demo_seed.py
"""
from decimal import Decimal

import requests
from stellar_sdk import Asset, Keypair, Network, Server, TransactionBuilder

from orbitsplit import Store, create_bill, reconcile

HORIZON = "https://horizon-testnet.stellar.org"
server = Server(HORIZON)


def fund(kp: Keypair) -> None:
    r = requests.get(f"https://friendbot.stellar.org?addr={kp.public_key}",
                     timeout=60)
    r.raise_for_status()


def pay(sender: Keypair, dest: str, amount: Decimal, memo: str) -> str:
    account = server.load_account(sender.public_key)
    tx = (TransactionBuilder(account, Network.TESTNET_NETWORK_PASSPHRASE,
                             base_fee=100)
          .append_payment_op(dest, Asset.native(), str(amount))
          .add_text_memo(memo)
          .set_timeout(120)
          .build())
    tx.sign(sender)
    return server.submit_transaction(tx)["hash"]


def main() -> None:
    receiver = Keypair.random()
    payers = {name: Keypair.random() for name in ("Asel", "Bima", "Citra")}
    print("receiver:", receiver.public_key)
    for kp in [receiver, *payers.values()]:
        fund(kp)
    print("friendbot funded 4 testnet accounts")

    store = Store("demo.db")
    bill = create_bill(store, "Dinner split — OrbitSplit demo",
                       receiver.public_key, Decimal("30"),
                       list(payers))
    for share in bill.shares:
        print(f"share {share.name}: {share.amount} XLM memo={share.memo}")

    # Two of three pay; Citra is the one the agent will keep chasing.
    for share in bill.shares[:2]:
        h = pay(payers[share.name], receiver.public_key,
                Decimal(share.amount), share.memo)
        print(f"{share.name} paid, tx {h}")

    newly = reconcile(store, bill)
    print(f"agent reconciled {len(newly)} shares; "
          f"progress {bill.progress:.0f}%, settled={bill.settled}")
    for share in bill.shares:
        print(f"  {share.name}: {share.status} tx={share.tx_hash}")
    print("verify: https://stellar.expert/explorer/testnet/account/"
          + receiver.public_key)


if __name__ == "__main__":
    main()
