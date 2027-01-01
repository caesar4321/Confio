"""Validate the mobile funding batch before inserting a Pago ASAP send."""
from django.conf import settings
from eth_abi import decode, encode
from eth_utils import keccak

from ramps.ve_pagomovil import VePagoMovilError

UNIT = 10**18


def snapshot(address, block):
    # The reservation holds a shared lock. Bound this to one RPC attempt.
    from cusd_plus.gm_holdings import MULTICALL3, SEL_BALANCE_OF, SEL_TRY_AGGREGATE
    from cusd_plus.tasks import _rpc_preferred_only as _rpc

    balance = SEL_BALANCE_OF + encode(["address"], [address])
    plus = settings.CUSD_PLUS_VAULT_ADDRESS
    calls = [
        (settings.CUSD_VAULT_ADDRESS, balance),
        (plus, balance),
        (plus, keccak(text="pPlus()")[:4]),
        (plus, keccak(text="lastOraclePrice()")[:4]),
    ]
    data = SEL_TRY_AGGREGATE + encode(["bool", "(address,bytes)[]"], [False, calls])
    result = _rpc("eth_call", [{"to": MULTICALL3, "data": "0x" + data.hex()}, hex(block)], timeout=2)
    rows, = decode(["(bool,bytes)[]"], bytes.fromhex(result[2:]))
    if len(rows) != len(calls):
        raise ValueError
    return tuple(int.from_bytes(raw, "big") if ok and len(raw) == 32 else None for ok, raw in rows)


def validate_reservation(sender, instance, raw=False, **kwargs):
    """ve_send.reserve builds this complete row under the account lock.
    Exclude imports, settlement updates, contract USDT and legacy direct USDT.
    """
    if (raw or not instance._state.adding or instance.provider != "pagoasap"
            or instance.direction != "off_ramp" or instance.status_detail != "awaiting_funding"
            or not settings.CUSD_CONVERSION_FEE_ENABLED):
        return
    section = (instance.metadata or {}).get("ve_send") or {}
    if section.get("funding_sender"):
        return
    try:
        gross = int(section["gross_wei"])
        block = int(section["created_block"])
        if gross <= 0 or block <= 0:
            raise ValueError
        liquid, owned, price, oracle = snapshot(instance.actor_address, block)
        short = gross - liquid
        if short <= 0:
            return
        if owned is None or not price or not oracle:
            raise ValueError
    except Exception:
        raise VePagoMovilError("No pudimos verificar tu saldo. Inténtalo de nuevo en un momento.") from None

    # Same two integer floors and two-wei cushion as cusdPlusVault.ts.
    shares = min(owned, (short * UNIT + price - 1) // price + 2)
    predicted = (shares * price // oracle) * oracle // UNIT
    if predicted < short:
        raise VePagoMovilError("Saldo insuficiente. Revisa el monto y tu saldo disponible.")
    if predicted < UNIT:
        raise VePagoMovilError(
            "La parte que sale de cUSD+ debe ser de al menos US$1. Usa solo tu saldo en cUSD o ajusta el monto."
        )
