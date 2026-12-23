"""Money-rails tests: address validation, payment URIs/global QR, transfers,
anchor discovery (offline, injected fetch)."""
import pytest

from orbitsplit import Store
from rails import (advance_transfer, anchor_discovery, create_transfer,
                   deposit_instruction, eip55_checksum, is_valid_bitcoin_address,
                   is_valid_evm_address, is_valid_solana_address, keccak256,
                   payment_uri, validate_address)

EVM = "0xde0b295669a9fd93d5f28d9ec85e40f4cb697bae"
EVM_CHECKSUMMED = "0xde0B295669a9FD93d5F28D9Ec85E40f4cb697BAe"  # EIP-55 vector
SOL = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BTC = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"  # BIP-173 vector
STELLAR = "GC6APNFB2XS2SRHNVS7WEBB4WHOYITH4IX2RH6GGKIMK2OREWQMGM5LE"


def test_keccak256_known_vector():
    assert keccak256(b"").hex() == (
        "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")


def test_eip55_checksum_and_validation():
    assert eip55_checksum(EVM) == EVM_CHECKSUMMED
    assert is_valid_evm_address(EVM_CHECKSUMMED)
    assert is_valid_evm_address(EVM)  # all-lower: no checksum embedded
    assert not is_valid_evm_address(EVM_CHECKSUMMED[:-1] + "f")  # bad checksum
    assert not is_valid_evm_address("0x1234")


def test_solana_and_bitcoin_validation():
    assert is_valid_solana_address(SOL)
    assert not is_valid_solana_address("0OIl-not-base58")
    assert is_valid_bitcoin_address(BTC)
    assert not is_valid_bitcoin_address(BTC[:-1] + "5")  # corrupted checksum
    assert is_valid_bitcoin_address("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")


def test_validate_address_normalizes_evm_and_rejects_typos():
    assert validate_address("base", EVM) == EVM_CHECKSUMMED
    with pytest.raises(ValueError, match="invalid Base address"):
        validate_address("base", "0xZZZ")
    with pytest.raises(ValueError, match="unknown chain"):
        validate_address("dogecoin", EVM)


def test_payment_uris_per_chain():
    assert payment_uri("stellar", STELLAR, "10", "USDC", memo="os-1") \
        .startswith("web+stellar:pay?")
    assert "asset_code=USDC" in payment_uri("stellar", STELLAR, "10", "USDC")
    evm_native = payment_uri("ethereum", EVM, "0.5", "ETH")
    assert evm_native == f"ethereum:{EVM_CHECKSUMMED}@1?value=500000000000000000"
    erc20 = payment_uri("base", EVM, "25", "USDC")
    assert erc20.startswith("ethereum:0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
                            "@8453/transfer?")
    assert "uint256=25000000" in erc20  # 25 USDC, 6 decimals
    sol = payment_uri("solana", SOL, "10", "USDC", memo="os-1")
    assert sol.startswith(f"solana:{SOL}?") and "spl-token=" in sol
    assert payment_uri("bitcoin", BTC, "0.001") == f"bitcoin:{BTC}?amount=0.001"
    with pytest.raises(ValueError, match="not offered"):
        payment_uri("bitcoin", BTC, "1", "USDC")


def test_deposit_instruction_warns_about_wrong_chain():
    inst = deposit_instruction("polygon", EVM, "10", "USDC")
    assert inst["chain_name"] == "Polygon"
    assert any("another network" in w for w in inst["warnings"])
    assert any("chain id 137" in w for w in inst["warnings"])
    assert "never custodies" in inst["custody"]


def test_transfers_lifecycle(tmp_path):
    store = Store(tmp_path / "t.db")
    dep = create_transfer(store, "deposit", "base", "25", address=EVM,
                          asset="USDC", memo="os-bill-1")
    assert dep.status == "awaiting" and dep.address == EVM_CHECKSUMMED
    wd = create_transfer(store, "withdrawal", "solana", "2", address=SOL)
    assert wd.status == "planned" and wd.asset == "SOL"
    advance_transfer(store, wd, "sent", tx_hash="abc123")
    advance_transfer(store, wd, "confirmed")
    assert store.fetch("transfers", wd.id, type(wd)).status == "confirmed"
    with pytest.raises(ValueError, match="backwards"):
        advance_transfer(store, wd, "planned")
    with pytest.raises(ValueError, match="unknown chain"):
        create_transfer(store, "deposit", "not-a-chain", "1", address=EVM)

def test_anchor_discovery_offline():
    toml = ('WEB_AUTH_ENDPOINT = "https://anchor.example/auth"\n'
            'TRANSFER_SERVER_SEP0024 = "https://anchor.example/sep24"\n'
            'DIRECT_PAYMENT_SERVER = "https://anchor.example/sep31"\n')
    info = ('{"deposit": {"USDC": {"enabled": true}},'
            ' "withdraw": {"USDC": {"enabled": true}},'
            ' "fee": {"enabled": false}}')
    data = anchor_discovery(
        "https://anchor.example",
        fetch=lambda url: toml if url.endswith("stellar.toml") else info)
    assert data["sep24_deposit_assets"] == ["USDC"]
    assert data["endpoints"]["direct_payment_server"].endswith("/sep31")
    assert data["interactive_withdraw_url"].endswith(
        "/transactions/withdraw/interactive")
