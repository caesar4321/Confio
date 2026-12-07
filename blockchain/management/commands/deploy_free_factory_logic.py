"""
Deploy the Cuenta inteligente factory logic that allows a price of zero
(decision 43, spec 5.6) to BSC via the KMS sponsor, and print the ONE Safe
batch that installs it and sets both plans free:

  MultiSendCallOnly (DELEGATECALL):
    factory.upgradeToAndCall(logic, 0x)
    factory.scheduleFee(1, 0, effectiveAt)
    factory.scheduleFee(2, 0, effectiveAt)

Only the logic contract is deployed; nothing here touches the proxy. The
production relay signs from the same KMS account, so a broadcast takes the
shared sponsor nonce lock and must run on the production host, like
deploy_hands_off_impls. The artifact must be built from this checkout's
source (its metadata keccak is compared). Mirrors
contracts/smart_account/script/FreeSmartAccountFactory.s.sol.

Usage:
  # Dry run: builds the transaction, estimates gas, broadcasts NOTHING (default):
  myvenv/bin/python manage.py deploy_free_factory_logic

  # Real deployment, requires BOTH flags:
  myvenv/bin/python manage.py deploy_free_factory_logic --broadcast --yes-mainnet
"""
import json
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from blockchain.management.commands.deploy_hands_off_impls import _address, _artifact, _rpc

SAFE = "0xF29A418744E793973BF4eEc676F8a30B2793b623"
FACTORY_PROXY = "0x339094A17605B842e0b2fc01441204E67020f953"
CUSD_PLUS = "0x3C29417eb4314155e63d4C7D4507852b87763Ed1"
STOCK_ROUTER = "0x40c8e134BCAf44EEf9e7D184846F36c9862329c3"
# Canonical Safe v1.3.0 MultiSendCallOnly (works with the v1.4.1 Safe).
MULTISEND_CALL_ONLY = "0x40A2aCCbd92BCA938b02010E17A5b8929b49130D"
UUPS_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
RECORD = Path(settings.BASE_DIR) / ".kms-local" / "kms_evm_multisig" / "free_factory_logic_deploy_bsc.json"


def batch_calldata(factory: str, logic: str, effective_at: int) -> str:
    """multiSend(bytes) over the three packed CALLs to the factory proxy."""
    from eth_abi import encode as abi_encode
    from eth_utils import keccak

    def sel(sig: str) -> bytes:
        return keccak(text=sig)[:4]

    upgrade = sel("upgradeToAndCall(address,bytes)") + abi_encode(["address", "bytes"], [logic, b""])
    monthly = sel("scheduleFee(uint8,uint256,uint64)") + abi_encode(["uint8", "uint256", "uint64"], [1, 0, effective_at])
    annual = sel("scheduleFee(uint8,uint256,uint64)") + abi_encode(["uint8", "uint256", "uint64"], [2, 0, effective_at])
    to = bytes.fromhex(factory[2:])
    payload = b"".join(
        b"\x00" + to + (0).to_bytes(32, "big") + len(d).to_bytes(32, "big") + d for d in (upgrade, monthly, annual)
    )
    return "0x" + (sel("multiSend(bytes)") + abi_encode(["bytes"], [payload])).hex()


class Command(BaseCommand):
    help = "Deploy the free-price Cuenta inteligente factory logic via the KMS sponsor and print the Safe batch"

    def add_arguments(self, parser):
        parser.add_argument("--broadcast", action="store_true", help="Actually send the transaction")
        parser.add_argument("--yes-mainnet", action="store_true", help="Required alongside --broadcast")
        parser.add_argument("--record", default=str(RECORD), help="JSON record of the deployment")
        parser.add_argument("--force", action="store_true", help="Deploy again although --record exists")

    def handle(self, *args, **options):
        from eth_abi import decode as abi_decode
        from eth_abi import encode as abi_encode
        from eth_utils import keccak, to_checksum_address
        import rlp

        from blockchain.evm_kms_signer import get_bsc_sponsor_signer_from_settings
        from smart_account import chain

        signer = get_bsc_sponsor_signer_from_settings()
        rpc_url, chain_id, deployer = settings.BSC_RPC_URL, settings.BSC_CHAIN_ID, signer.address
        if int(chain_id) != 56:
            raise CommandError(f"BSC mainnet only (chain {chain_id})")
        factory = _address(chain.factory_address(), "SMART_ACCOUNT_FACTORY_ADDRESS")
        if factory != FACTORY_PROXY:
            raise CommandError(f"SMART_ACCOUNT_FACTORY_ADDRESS is {factory}, expected {FACTORY_PROXY}")

        def call(to, signature, out_types=("address",), args_types=(), args=()):
            data = keccak(text=signature)[:4] + (abi_encode(list(args_types), list(args)) if args_types else b"")
            raw = _rpc(rpc_url, "eth_call", [{"to": to, "data": "0x" + data.hex()}, "latest"])
            return abi_decode(list(out_types), bytes.fromhex(raw[2:]))[0]

        if to_checksum_address(call(factory, "owner()")) != SAFE:
            raise CommandError("factory is not owned by the Safe")
        if (to_checksum_address(call(factory, "CUSD_PLUS()")) != CUSD_PLUS
                or to_checksum_address(call(factory, "STOCK_ROUTER()")) != STOCK_ROUTER):
            raise CommandError("factory immutables differ from the constants here")
        if call(factory, "implementationCount()", ("uint256",)) != 2:
            raise CommandError("expected the hands-off factory (two implementations)")

        art = _artifact("smart_account", "ConfioSmartAccountFactory.sol", "ConfioSmartAccountFactory")
        code = bytes.fromhex(art["bytecode"]["object"].removeprefix("0x"))
        runtime = bytes.fromhex(art["deployedBytecode"]["object"].removeprefix("0x"))
        if len(runtime) > 24_576:
            raise CommandError(f"runtime is {len(runtime)} bytes: over EIP-170")
        data = code + abi_encode(["address", "address"], [CUSD_PLUS, STOCK_ROUTER])

        balance = int(_rpc(rpc_url, "eth_getBalance", [deployer, "latest"]), 16)
        nonce = int(_rpc(rpc_url, "eth_getTransactionCount", [deployer, "pending"]), 16)
        gas_price = max(int(_rpc(rpc_url, "eth_gasPrice", []), 16), int(settings.CUSD_PLUS_GAS_PRICE_FLOOR_WEI))
        gas_price = (gas_price * 12) // 10
        gas = int(_rpc(rpc_url, "eth_estimateGas", [{"from": deployer, "data": "0x" + data.hex()}]), 16)
        predicted = to_checksum_address(keccak(rlp.encode([bytes.fromhex(deployer[2:]), nonce]))[-20:])
        self.stdout.write(f"Deployer (KMS sponsor): {deployer}")
        self.stdout.write(f"Chain {chain_id} · balance {balance/1e18:.6f} BNB · nonce {nonce} · "
                          f"gasPrice {gas_price/1e9:.3f} gwei")
        self.stdout.write(f"ConfioSmartAccountFactory (free logic) → {predicted}  ({len(runtime)} bytes runtime, "
                          f"~{gas} gas, ≈ {gas*gas_price/1e18:.6f} BNB)")

        if not options["broadcast"]:
            self.stdout.write(self.style.WARNING("\nDRY RUN — nothing broadcast. Re-run with --broadcast --yes-mainnet."))
            return
        if not options["yes_mainnet"]:
            raise CommandError("--broadcast requires --yes-mainnet to confirm a real mainnet deployment.")
        if Path(options["record"]).exists() and not options["force"]:
            raise CommandError(f"{options['record']} exists: the logic was deployed already (use its Safe batch), "
                               "or pass --force to deploy again")
        if balance < gas * gas_price * 13 // 10:
            raise CommandError(f"Insufficient BNB: have {balance/1e18:.6f}")
        from django.core.cache import cache
        from cusd_plus.sponsor_7702 import (
            PolicyError, acquire_sponsor_nonce_lock, release_sponsor_nonce_lock, require_shared_nonce_lock,
        )
        try:
            require_shared_nonce_lock()
        except PolicyError:
            raise CommandError("broadcast must run on the production host (ssh confio-prod): the sponsor nonce "
                               "lock would not be shared with the relay")

        token = acquire_sponsor_nonce_lock(ttl_s=120)
        if token is None:
            raise CommandError("could not acquire the sponsor nonce lock")
        try:
            nonce = int(_rpc(rpc_url, "eth_getTransactionCount", [deployer, "pending"]), 16)
            at = to_checksum_address(keccak(rlp.encode([bytes.fromhex(deployer[2:]), nonce]))[-20:])
            tx = {"chainId": chain_id, "nonce": nonce, "gasPrice": gas_price, "gas": int(gas * 13 // 10),
                  "to": b"", "value": 0, "data": "0x" + data.hex()}
            raw, _ = signer.sign_transaction(tx)
            if cache.get("bsc_sponsor_nonce_lock") != token:
                raise CommandError("lost the sponsor nonce lock; nothing sent")
            sent = _rpc(rpc_url, "eth_sendRawTransaction", [raw])
        finally:
            release_sponsor_nonce_lock(token)
        self.stdout.write(f"\nsent {sent} (logic will be at {at})")
        receipt = None
        for _ in range(90):
            receipt = _rpc(rpc_url, "eth_getTransactionReceipt", [sent])
            if receipt:
                break
            time.sleep(2)
        if not receipt or receipt["status"] != "0x1":
            raise CommandError(f"deploy failed or timed out: {sent}; check {at} before any re-run")
        logic = to_checksum_address(receipt["contractAddress"])
        if logic != at:
            raise CommandError(f"address mismatch: {logic} != {at}")
        self.stdout.write(f"deployed at {logic}, block {int(receipt['blockNumber'], 16)}")

        # Read back what the Safe will install.
        if (to_checksum_address(call(logic, "CUSD_PLUS()")) != CUSD_PLUS
                or to_checksum_address(call(logic, "STOCK_ROUTER()")) != STOCK_ROUTER
                or "0x" + call(logic, "proxiableUUID()", ("bytes32",)).hex() != UUPS_SLOT
                or call(logic, "FEE_CHANGE_DELAY()", ("uint64",)) != 30 * 86400):
            raise CommandError("logic read-back differs: do NOT install it")
        onchain = bytearray.fromhex(_rpc(rpc_url, "eth_getCode", [logic, "latest"])[2:])
        local = bytearray(runtime)
        for refs in (art["deployedBytecode"].get("immutableReferences") or {}).values():
            for ref in refs:
                start, length = int(ref["start"]), int(ref["length"])
                onchain[start:start + length] = bytes(length)
                local[start:start + length] = bytes(length)
        if onchain != local:
            raise CommandError("deployed runtime differs from the artifact (immutables masked): do NOT install it")

        effective_at = int(time.time())
        multisend = batch_calldata(factory, logic, effective_at)
        self.stdout.write(self.style.SUCCESS(f"\nDEPLOYED ConfioSmartAccountFactory (free logic): {logic}"))
        self.stdout.write(f"Safe tx: to {MULTISEND_CALL_ONLY}, operation 1, value 0, data:\n{multisend}")
        record = Path(options["record"])
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({
            "network": "bsc", "chain_id": chain_id, "deployer": deployer,
            "logic": {"address": logic, "tx": sent, "block": int(receipt["blockNumber"], 16), "nonce": nonce,
                      "constructor_args": "0x" + abi_encode(["address", "address"], [CUSD_PLUS, STOCK_ROUTER]).hex()},
            "safe_batch": {"to": MULTISEND_CALL_ONLY, "operation": 1, "value": 0, "effective_at": effective_at,
                           "data": multisend},
        }, indent=2) + "\n")
        self.stdout.write(f"Record: {record}")
