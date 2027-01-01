"""Recover only terminal VES holds. Never recreate or confirm a pay-in.

VEX Pay /onward-usdt documents held as final. Commit each intent before
sending. Never replace a quote after acceptance might have been requested.
"""

import re
from datetime import timedelta
from decimal import Decimal as D

from django.db import transaction
from django.utils import timezone

from ramps.models import RampTransaction as Ramp
from ramps.vexpay import _section, enabled, _attach_arrival
from ramps.signals import find_provider_tx_hash

HELD = "needs_review:onward_held:insufficient_balance"
KEY = "held_settlement"


class Review(Exception):
    """Fail closed. Existing needs_review and operations alert remain active."""


def require(ok):
    if not ok:
        raise Review()


def amount(value):
    require(re.fullmatch(r"\d+(?:\.\d+)?", str(value)))
    return D(str(value))


def eligible(r):
    from users.models import Account
    from conversion.models import Conversion

    s = _section(r)
    pid = r.provider_order_id
    require(
        enabled()
        and r.provider == "vexpay"
        and r.direction == "on_ramp"
        and r.status == "PROCESSING"
        and r.status_detail == HELD
        and r.destination == "cusd_plus"
        and r.fiat_currency == "VES"
        and r.crypto_currency == "USDT"
        and r.actor_type == "user"
        and not r.actor_business_id
        and r.actor_user_id
        and not r.conversion_id
        and r.final_amount is None
        and r.crypto_amount_actual is None
        and not find_provider_tx_hash(r.metadata)
        and not r.metadata.get("bsc_arrival_tx_hash")
        and s.get("method") == "pago_movil"
        and s.get("phase") == "submitted"
        and s.get("payment_status") == "COMPLETED"
        and not s.get("over_limit_alerted")
        and pid
        and pid == s.get("accepted_payment_id") == s.get("payment_id")
        and r.external_id == str(r.internal_id)
        and s.get("network") == "BEP20"
        and r.crypto_amount_estimated
        and r.crypto_amount_estimated > 0
        and r.fiat_amount == amount(s.get("expected_ves"))
        and re.fullmatch("0x[a-fA-F0-9]{40}", r.actor_address)
    )
    require(
        Account.objects.filter(
            user_id=r.actor_user_id,
            account_type="personal",
            bsc_address__iexact=r.actor_address,
            owner_ban_suspended_at=None,
            deleted_at=None,
            user__is_active=True,
        ).count()
        == 1
    )
    require(not Ramp.objects.filter(provider="vexpay", provider_order_id=pid).exclude(pk=r.pk).exists())
    require(
        not Conversion.objects.filter(
            user_bsc_address__iexact=r.actor_address, created_at__gte=r.created_at
        ).exists()
    )


def confirm(r, c):
    p = c.get_payment(r.provider_order_id)
    o = p.get("onwardPayout") or {}
    require(
        p.get("status") == "COMPLETED"
        and p.get("paymentId") == r.provider_order_id
        and p.get("externalRef") == r.external_id
        and not p.get("splits")
        and o.get("status") == "held"
        and o.get("reason") == "insufficient_balance"
        and o.get("network") == "BEP20"
        and o.get("address", "").lower() == r.actor_address.lower()
        and not any(o.get(k) for k in ("conversionId", "payoutId", "txHash", "amountUsdt"))
        and amount(p.get("vesAmount")) == r.fiat_amount
        and amount(p.get("usdAmount")) == amount(_section(r).get("paid_usd"))
    )
    net = amount(p.get("netVes"))
    require(net > 0 and net + amount(p.get("feeVes")) == r.fiat_amount)
    return net


def network(c):
    (n,) = [x for x in c.crypto_networks() if x["network"] == "BEP20"]
    require(n["available"] and n["payoutEnabled"] and n["currency"] == "USDT")
    return amount(n["payoutFee"]), amount(n["minPayout"])


def prepare(r, c, net, ref):
    pid = r.provider_order_id
    ledger = c._request("GET", "/v1/balance/transactions", params={"paymentId": pid})
    rows = ledger["items"]
    require(
        not ledger.get("nextCursor")
        and len(rows) == 2
        and all(x["paymentId"] == pid for x in rows)
        and {x["type"]: D(str(x["amountVes"])) for x in rows}
        == {"payment": r.fiat_amount, "fee": net - r.fiat_amount}
    )
    # Isolate the receipt. No other credit may finance this recovery.
    b = c.balance()
    require(
        amount(b["availableVes"]) == net == amount(b["platformAvailableVes"])
        and not amount(b["unconfirmedVes"])
        and not amount(b["heldVes"])
    )
    recent = c._request("GET", "/v1/balance/transactions", params={"limit": 5})["items"]
    require({x["id"] for x in recent[:2]} == {x["id"] for x in rows})
    fee, minimum = network(c)
    quote = c._request("POST", "/v1/conversions/quotes", json_body={"sourceAmountVes": str(net)})
    target = amount(quote["targetAmountUsdt"])
    terms = _section(r)["fee_terms"]
    require(
        quote["sourceCurrency"] == "VES"
        and amount(quote["sourceAmountVes"]) == net
        and quote["id"]
        and target == target.quantize(D(".01"))
        and fee == amount(terms["payout_fee_usdt"])
        and target - fee >= minimum
        and target - fee - amount(terms["preview_arrival_gap"]) >= r.crypto_amount_estimated
    )
    return dict(
        ref=ref,
        quote=quote["id"],
        net=str(net),
        target=str(target),
        fee=str(fee),
        send=format(target - fee, ".2f"),
        wallet=r.actor_address,
        pid=pid,
        started=timezone.now().isoformat(),
    )


def save(r, old, new, *, receipt=None):
    # CAS against a committed intent. Never hold row locks during HTTP.
    with transaction.atomic(durable=True):
        row = Ramp.objects.select_for_update().get(pk=r.pk)
        require(
            row.status == "PROCESSING"
            and row.status_detail == HELD
            and row.metadata.get(KEY) == old
            and row.provider_order_id == new["pid"]
            and row.actor_address == new["wallet"]
            and row.actor_user_id == r.actor_user_id
            and not row.conversion_id
        )
        if receipt is None:
            if not new.get("payout"):
                eligible(row)
        else:
            row.crypto_amount_actual = receipt
            row.completed_at = timezone.now()
            row.status, row.status_detail = "COMPLETED", "delivered"
        row.metadata = {**row.metadata, KEY: new}
        row.save()
    return row


def _resume(r, c):
    state = r.metadata.get(KEY)
    ref = "held-" + r.internal_id.hex
    if not state:
        eligible(r)
        net = confirm(r, c)
        state = prepare(r, c, net, ref)
        r = save(r, None, state)
        fx = c._request(
            "POST",
            "/v1/conversions",
            json_body={"quoteId": state["quote"], "reference": ref},
            idempotency_key=ref,
        )
    else:
        require(
            state["pid"] == r.provider_order_id
            and state["wallet"] == r.actor_address
            and state["ref"] == ref
        )
        if state.get("conversion"):
            fx = c._request("GET", "/v1/conversions/" + state["conversion"])
            require(fx["id"] == state["conversion"])
        else:
            # Lost acknowledgement. Only adopt the unique original receipt.
            matches = [
                x for x in c._request("GET", "/v1/conversions")["items"] if x.get("reference") == ref
            ]
            require(len(matches) == 1)
            fx = matches[0]
    require(
        fx["reference"] == ref
        and fx["sourceCurrency"] == "VES"
        and amount(fx["sourceAmountVes"]) == D(state["net"])
        and amount(fx["targetAmountUsdt"]) == D(state["target"])
        and fx["id"]
    )
    if not state.get("conversion"):
        new = dict(state, conversion=fx["id"])
        r = save(r, state, new)
        state = new
    require(fx["status"] == "COMPLETED")
    payout = state.get("payout")
    if not payout and state.get("sending"):
        # A signed notification locates a lost acknowledgement even after
        # auto-conversion. It never proves delivery or authorizes a send.
        from ramps.models import RampWebhookEvent

        hints = set(
            RampWebhookEvent.objects.filter(
                provider="vexpay",
                event_type__in=("payout.completed", "payout.failed"),
                payload__data__idempotencyKey=ref,
            ).values_list("payload__data__payoutId", flat=True)
        )
        if hints:
            require(len(hints) == 1)
            payout = hints.pop()
            require(isinstance(payout, str) and re.fullmatch("[a-zA-Z0-9_-]+", payout))
    if payout:
        out = c._request("GET", "/v1/crypto/payouts/" + payout)
        require(out["id"] == payout)
    else:
        require(confirm(r, c) == D(state["net"]))
        fee, minimum = network(c)
        require(
            fee == D(state["fee"])
            and D(state["send"]) == D(state["target"]) - fee
            and D(state["send"]) >= max(minimum, r.crypto_amount_estimated)
        )
        # A previous attempt may have crashed before POST. Treat every
        # replay as a possible first debit, including a new locked check.
        from datetime import datetime

        now = timezone.now()
        started = state.get("sending") or now.isoformat()
        require(now - datetime.fromisoformat(started) < timedelta(hours=1))
        bal = c._request("GET", "/v1/crypto/balance")
        require(
            amount(bal["availableUsdt"]) == D(state["target"])
            and not amount(bal["pendingPayoutUsdt"])
            and not amount(bal["heldUsdt"])
        )
        new = dict(state, sending=started, attempts=state.get("attempts", 0) + 1)
        r = save(r, state, new)
        state = new
        out = c._request(
            "POST",
            "/v1/crypto/payouts",
            json_body={
                "network": "BEP20",
                "address": state["wallet"],
                "amountUsdt": state["send"],
                "idempotencyKey": ref,
            },
        )
    require(
        out["id"]
        and out["idempotencyKey"] == ref
        and out["currency"] == "USDT"
        and out["network"] == "BEP20"
        and out["address"].lower() == state["wallet"].lower()
        and amount(out["amount"]) == D(state["send"])
        and amount(out["fee"]) == D(state["fee"])
    )
    if not state.get("payout"):
        new = dict(state, payout=out["id"])
        r = save(r, state, new)
        state = new
    require(
        out["status"].lower() == "completed" and re.fullmatch("0x[a-fA-F0-9]{64}", out.get("txHash") or "")
    )
    from cusd_plus.tasks import _rpc
    from ramps.bsc_provider_hash import verify_delivery

    proof = verify_delivery(_rpc, out["txHash"], r.actor_address.lower(), D(state["send"]))
    require(isinstance(proof, tuple) and proof[0] >= r.crypto_amount_estimated)
    require(confirm(r, c) == D(state["net"]))
    r = save(r, state, dict(state, txHash=out["txHash"]), receipt=proof[0])
    _attach_arrival(r)
    return r


def recover(r, client):
    from django.db import connection

    if not connection.get_autocommit():
        return r
    if r.status != "PROCESSING" or r.status_detail != HELD:
        return r
    try:
        return _resume(r, client)
    except Review:
        return Ramp.objects.get(pk=r.pk)


def reconcile():
    import logging
    from ramps.vexpay_client import VexPayClient

    client = VexPayClient()
    if not client.is_configured:
        return
    rows = Ramp.objects.filter(
        provider="vexpay", direction="on_ramp", status="PROCESSING", status_detail=HELD
    ).order_by("-created_at")
    for row in rows.iterator():
        try:
            recover(row, client)
        except Exception as exc:
            logging.getLogger(__name__).warning("Held topup check failed (%s)", type(exc).__name__)
