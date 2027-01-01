from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from users.models import Account
from ramps.models import RampTransaction
from ramps import vexpay_held as h

ADDRESS = "0x" + "ab" * 20


@override_settings(VE_PAGOMOVIL_TOPUP_ENABLED=True)
class HeldTests(TestCase):
    def setUp(self):
        u = get_user_model().objects.create(username="held-test", firebase_uid="held-test")
        Account.objects.get_or_create(user=u, account_type="personal", account_index=0)
        Account.objects.filter(user=u, account_type="personal").update(bsc_address=ADDRESS)
        r = RampTransaction(
            provider="vexpay",
            direction="on_ramp",
            actor_user=u,
            actor_address=ADDRESS,
            provider_order_id="pay",
            status="PROCESSING",
            status_detail=h.HELD,
            fiat_amount=D("100"),
            fiat_currency="VES",
            crypto_currency="USDT",
            crypto_amount_estimated=D("8"),
            destination="cusd_plus",
            metadata={
                "vexpay": dict(
                    payment_id="pay",
                    accepted_payment_id="pay",
                    paid_usd="10",
                    expected_ves="100",
                    network="BEP20",
                    payment_status="COMPLETED",
                    phase="submitted",
                    method="pago_movil",
                    fee_terms={"preview_arrival_gap": "0.10", "payout_fee_usdt": "0.20"},
                )
            },
        )
        r.external_id = str(r.internal_id)
        r.save()
        self.r = r
        self.ref = "held-" + r.internal_id.hex
        self.p = dict(
            paymentId="pay",
            externalRef=r.external_id,
            status="COMPLETED",
            usdAmount="10",
            vesAmount="100",
            feeVes="2",
            netVes="98",
            onwardPayout=dict(
                status="held", reason="insufficient_balance", network="BEP20", address=ADDRESS
            ),
        )
        self.rows = [
            dict(id=1, paymentId="pay", type="payment", amountVes="100"),
            dict(id=2, paymentId="pay", type="fee", amountVes="-2"),
        ]
        self.fx = dict(
            id="fx",
            sourceCurrency="VES",
            sourceAmountVes="98",
            targetAmountUsdt="9",
            reference="held-" + r.internal_id.hex,
            status="COMPLETED",
        )
        self.out = dict(
            id="out",
            currency="USDT",
            network="BEP20",
            address=ADDRESS,
            amount="8.80",
            fee="0.20",
            idempotencyKey=self.ref,
            status="processing",
        )
        self.posts = []
        self.timeout = None

    def get_payment(self, pid):
        return self.p

    def crypto_networks(self):
        return [
            dict(
                currency="USDT",
                network="BEP20",
                available=True,
                payoutEnabled=True,
                payoutFee="0.20",
                minPayout="1",
            )
        ]

    def balance(self):
        return dict(availableVes="98", platformAvailableVes="98", heldVes="0", unconfirmedVes="0")

    def _request(self, method, path, **kw):
        if method == "POST":
            self.posts.append((path, kw))
            if self.timeout == path:
                raise TimeoutError()
        if path == "/v1/conversions" and method == "GET":
            return dict(items=[self.fx])
        return {
            "/v1/balance/transactions": dict(items=self.rows),
            "/v1/conversions/quotes": dict(self.fx, id="quote"),
            "/v1/conversions": self.fx,
            "/v1/conversions/fx": self.fx,
            "/v1/crypto/balance": dict(
                availableUsdt=getattr(self, "balance_usdt", "9"), pendingPayoutUsdt="0", heldUsdt="0"
            ),
            "/v1/crypto/payouts": self.out,
            "/v1/crypto/payouts/out": self.out,
        }[path]

    def resume(self):
        self.r.refresh_from_db()
        return h._resume(self.r, self)

    def test_reversal_wrong_address_and_existing_conversion_block(self):
        for change in [dict(address="0x" + "cd" * 20), dict(status="sending"), dict(conversionId="other")]:
            with patch.dict(self.p["onwardPayout"], change), self.assertRaises(h.Review):
                self.resume()
        self.p["status"] = "REVERSED"
        with self.assertRaises(h.Review):
            self.resume()
        self.assertFalse(self.posts)

    def test_wrong_ledger_and_bad_quote(self):
        self.rows[1]["amountVes"] = "-4"
        with self.assertRaises(h.Review):
            self.resume()
        self.assertFalse(self.posts)
        self.rows[1]["amountVes"] = "-2"
        self.fx["targetAmountUsdt"] = "8.25"
        with self.assertRaises(h.Review):
            self.resume()
        self.assertEqual(len(self.posts), 1)

    def test_lost_conversion_response_adopt_by_reference(self):
        self.timeout = "/v1/conversions"
        with self.assertRaises(TimeoutError):
            self.resume()
        with self.assertRaises(h.Review):
            self.resume()
        self.assertEqual([p for p, k in self.posts].count("/v1/conversions"), 1)
        self.assertEqual(self.posts[-1][0], "/v1/crypto/payouts")

    def test_lost_send_reuses_identical_key_and_never_sends_after_ack(self):
        self.timeout = "/v1/crypto/payouts"
        with self.assertRaises(TimeoutError):
            self.resume()
        self.timeout = None
        with self.assertRaises(h.Review):
            self.resume()
        self.assertEqual(self.posts[-1], self.posts[-2])
        for _ in range(3):
            with self.assertRaises(h.Review):
                self.resume()
        self.assertEqual(len(self.posts), 4)

    @patch("ramps.vexpay_held._attach_arrival")
    @patch("ramps.bsc_provider_hash.verify_delivery")
    def test_delayed_proof(self, proof, attach):
        self.out.update(status="completed", txHash="0x" + "ab" * 32)
        proof.return_value = None
        with self.assertRaises(h.Review):
            self.resume()
        proof.return_value = (D("8.70"), 0)
        done = self.resume()
        self.assertEqual(done.status, "COMPLETED")
        self.assertEqual(done.crypto_amount_actual, D("8.70"))
        attach.assert_called_once()
        self.assertEqual(len(self.posts), 3)

    def test_racing_reservation(self):
        with self.assertRaises(h.Review):
            self.resume()
        self.r.refresh_from_db()
        with self.assertRaises(h.Review):
            h.save(self.r, None, self.r.metadata[h.KEY])

    def test_webhook_recovers_lost_ack_without_reposting(self):
        from ramps.models import RampWebhookEvent

        self.timeout = "/v1/crypto/payouts"
        with self.assertRaises(TimeoutError):
            self.resume()
        RampWebhookEvent.objects.create(
            provider="vexpay",
            event_id="notice",
            event_type="payout.completed",
            payload={"data": {"idempotencyKey": self.ref, "payoutId": "out"}},
        )
        with patch("ramps.vexpay_held.eligible", side_effect=AssertionError), self.assertRaises(h.Review):
            self.resume()
        self.r.refresh_from_db()
        self.assertEqual(self.r.metadata[h.KEY]["payout"], "out")
        self.assertEqual(len(self.posts), 3)

    def test_crash_before_post_then_changed_balance(self):
        self.timeout = "/v1/crypto/payouts"
        with self.assertRaises(TimeoutError):
            self.resume()
        self.balance_usdt = "0"
        with self.assertRaises(h.Review):
            self.resume()
        self.assertEqual(len(self.posts), 3)
