from decimal import Decimal
from unittest.mock import patch

from django.db.models.signals import pre_save
from django.test import SimpleTestCase, override_settings
from eth_abi import encode

from ramps import ve_pagomovil as ve, ve_send
from ramps.models import RampTransaction
from ramps.pagoasap_wallet import UNIT

OWNER = "0x" + "ab" * 20


@override_settings(VE_PAGOMOVIL_SEND_PROVIDER="pagoasap", VE_PAGOMOVIL_SEND_MIN_USD="",
                   CUSD_CONVERSION_FEE_ENABLED=True, CUSD_VAULT_ADDRESS="0x" + "bc" * 20,
                   CUSD_PLUS_VAULT_ADDRESS="0x" + "cd" * 20)
class WalletTests(SimpleTestCase):
    def setUp(self):
        rpc = patch("cusd_plus.tasks._rpc_preferred_only")
        self.rpc = rpc.start()
        self.addCleanup(rpc.stop)
        self.row = RampTransaction(provider="pagoasap", direction="off_ramp",
                                   status_detail="awaiting_funding", actor_address=OWNER,
                                   metadata={"ve_send": {"created_block": 175, "gross_wei": str(UNIT)}})

    def check(self):
        pre_save.send(sender=RampTransaction, instance=self.row, raw=False, using="default", update_fields=None)

    def balances(self, *values):
        rows = [(True, x.to_bytes(32, "big")) if x is not None else (False, b"") for x in values]
        self.rpc.return_value = "0x" + encode(["(bool,bytes)[]"], [rows]).hex()

    def test_floor(self):
        key = "VE_PAGOMOVIL_SEND_MIN_USD"
        for setting in ("", "0.10", "NaN", "invalid"):
            with self.settings(VE_PAGOMOVIL_SEND_MIN_USD=setting):
                self.assertEqual(ve.optional_limit(key), 1)
                with self.assertRaises(ve_send.VeSendLimitError):
                    ve_send.check_limits(None, Decimal("0.99"))
        with self.settings(VE_PAGOMOVIL_SEND_MIN_USD="3"):
            self.assertEqual(ve.optional_limit(key), 3)
        with self.settings(VE_PAGOMOVIL_SEND_PROVIDER="other"):
            self.assertEqual(ve.optional_limit(key), 1)
            with self.assertRaises(ve_send.VeSendLimitError):
                ve_send.check_limits(None, Decimal("0.90"), provider="pagoasap")
        with self.settings(VE_PAGOMOVIL_TOPUP_MIN_USD="", BOLIVIA_QR_SEND_MIN_USD=""):
            self.assertIsNone(ve.optional_limit("VE_PAGOMOVIL_TOPUP_MIN_USD"))
            self.assertIsNone(ve.optional_limit("BOLIVIA_QR_SEND_MIN_USD"))

    def test_liquid_only(self):
        self.balances(UNIT, None, None, None)
        self.check()
        self.assertEqual(self.rpc.call_count, 1)
        self.assertEqual(self.rpc.call_args.args[1][1], "0xaf")

    def test_exact_mixed(self):
        self.row.metadata["ve_send"]["gross_wei"] = str(2 * UNIT)
        self.balances(UNIT, UNIT, UNIT, UNIT)
        self.check()

    def test_small_draw_even_with_large_savings(self):
        self.balances(UNIT // 2, UNIT * 10, UNIT, UNIT)
        with self.assertRaisesRegex(ve.VePagoMovilError, "cUSD"):
            self.check()

    def test_oracle_rounding(self):
        self.balances(0, UNIT, UNIT, UNIT + 1)
        with self.assertRaisesRegex(ve.VePagoMovilError, "insuficiente"):
            self.check()
        self.balances(0, UNIT + 2, UNIT, UNIT + 1)
        self.check()

    def test_unavailable(self):
        self.balances(0, UNIT, 0, UNIT)
        with self.assertRaisesRegex(ve.VePagoMovilError, "verificar"):
            self.check()
        self.rpc.side_effect = [TimeoutError(), "0x"]
        for _ in range(2):
            with self.assertRaisesRegex(ve.VePagoMovilError, "verificar"):
                self.check()

    def test_skips_other_funding_and_updates(self):
        with self.settings(CUSD_CONVERSION_FEE_ENABLED=False):
            self.check()
        self.row.metadata["ve_send"]["funding_sender"] = OWNER
        self.check()
        self.row.metadata["ve_send"].pop("funding_sender")
        self.row._state.adding = False
        self.check()
        self.rpc.assert_not_called()
