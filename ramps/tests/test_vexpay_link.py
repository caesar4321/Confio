from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from ramps import vexpay_link as link
from ramps.tests.test_bsc_provider_hash import WALLET, TX, topic

VAULT = '0x' + '33' * 20
SWEEP = '0x' + 'aa' * 32


@override_settings(CUSD_PLUS_VAULT_ADDRESS=VAULT)
class SweepLinkTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create(username='link-test', firebase_uid='link-test')
        common = dict(actor_type='user', actor_address=WALLET, actor_user=user, status='COMPLETED')
        self.ramp = link.RampTransaction.objects.bulk_create([link.RampTransaction(
            **common, provider='vexpay', direction='on_ramp', destination='cusd_plus',
            completed_at=timezone.now(), metadata=dict(bsc_arrival_tx_hash=TX, bsc_arrival_source='provider_hash',
                bsc_arrival_amount='10.000000', bsc_arrival_log_index=1))])[0]
        self.kw = dict(**common, conversion_type='to_savings', source='external_deposit',
                       user_bsc_address=WALLET, to_transaction_hash=SWEEP,
                       from_amount=Decimal('10.000002'), gross_amount_exact=Decimal('10.000002'),
                       to_amount=Decimal('9.910001'), net_amount_exact=Decimal('9.910001982'))
        self.c = link.Conversion.objects.bulk_create([link.Conversion(**self.kw)])[0]

    def test_silent_and_idempotent(self):
        with patch.object(link, 'proven', return_value=True), patch.object(link.RampTransaction, 'save') as save:
            self.assertEqual(link.reconcile(self.ramp.pk), 'verified')
            self.assertEqual(link.reconcile(self.ramp.pk, apply=True), 'linked')
            self.assertEqual(link.reconcile(self.ramp.pk, apply=True), 'unmatched')
            save.assert_not_called()
        self.ramp.refresh_from_db()
        self.c.refresh_from_db()
        self.assertEqual(self.ramp.conversion_id, self.c.pk)
        self.assertEqual(self.ramp.final_amount, self.c.to_amount)
        self.assertEqual(self.c.source, 'ramp')
        self.assertEqual(link.UnifiedTransactionTable.objects.filter(ramp_transaction=self.ramp).count(), 1)

    def test_ambiguous_or_wrong_owner_address(self):
        second = link.Conversion.objects.bulk_create([link.Conversion(**dict(
            self.kw, to_transaction_hash='0x' + '88' * 32))])[0]
        self.assertIsNone(link.candidate(self.ramp))
        link.Conversion.objects.filter(pk=second.pk).update(gross_amount_exact=Decimal('11'))
        self.ramp.actor_address = VAULT
        self.assertIsNone(link.candidate(self.ramp))

    def test_display_precision_does_not_replace_exact_dust_bound(self):
        row = link.Conversion.objects.filter(pk=self.c.pk)
        row.update(from_amount=Decimal('10.000001'), gross_amount_exact=Decimal('10.0000017'))
        self.assertEqual(link.candidate(self.ramp).pk, self.c.pk)
        row.update(from_amount=Decimal('10.000002'), gross_amount_exact=Decimal('10.0000021'))
        self.assertIsNone(link.candidate(self.ramp))

    def test_poll_recovers_only_proven_orders(self):
        with patch('django.core.cache.cache.add', return_value=True), patch.object(
                link, 'proven', side_effect=[False, True]) as proof:
            link.retry_missed_links()
            self.ramp.refresh_from_db()
            self.assertIsNone(self.ramp.conversion_id)
            link.retry_missed_links()
            link.retry_missed_links()
            self.assertEqual(proof.call_count, 2)
            self.ramp.refresh_from_db()
            self.assertEqual(self.ramp.conversion_id, self.c.pk)

    def test_rollback_history_failure(self):
        with patch.object(link, 'proven', return_value=True), patch(
                'ramps.signals.sync_unified_transaction_from_ramp', return_value=None):
            with self.assertRaises(ValueError):
                link.reconcile(self.ramp.pk, apply=True)
        self.ramp.refresh_from_db()
        self.c.refresh_from_db()
        self.assertIsNone(self.ramp.conversion_id)
        self.assertEqual(self.c.source, 'external_deposit')

    def test_concurrent_change(self):
        def changed(_):
            link.Conversion.objects.filter(pk=self.c.pk).update(source='ramp')
            return True
        with patch.object(link, 'proven', side_effect=changed):
            self.assertEqual(link.reconcile(self.ramp.pk, apply=True), 'changed')

    @patch('cusd_plus.tasks._get_logs_chunked')
    @patch('cusd_plus.tasks._rpc')
    def test_chain_proof(self, rpc, logs):
        def event(tx, sender, receiver, units, asset=link.USDT_BSC):
            return dict(address=asset, transactionHash=tx, blockHash=tx, logIndex='0x1',
                        topics=[link.TRANSFER_TOPIC, topic(sender), topic(receiver)],
                        data=hex(units * 10**12))
        a = event(TX, VAULT, WALLET, 10000000)
        b = event(SWEEP, WALLET, VAULT, 10000002)
        mint = event(SWEEP, '0x' + '00' * 20, WALLET, 9000000, VAULT)
        receipts = {tx: dict(transactionHash=tx, blockHash=tx, blockNumber=hex(n),
                             status='0x1', logs=events)
                    for n, tx, events in [(1, TX, [a]), (2, SWEEP, [b, mint])]}
        rpc.side_effect = lambda method, args: receipts[args[0]] if args else '0xff'
        key = link.fingerprint(self.ramp, self.c)
        logs.side_effect = [[a], [b], [a], [b, b], [], [a], [dict(b, removed=True)]]
        self.assertTrue(link.proven(key))
        for _ in range(3):
            self.assertFalse(link.proven(key))
        receipts[SWEEP]['logs'].pop()
        self.assertFalse(link.proven(key))

    def koywe(self, **overrides):
        values = dict(provider='koywe', final_currency=link.RAW_USDT_BSC,
                      final_amount=Decimal('10'), crypto_amount_actual=Decimal('10'))
        link.RampTransaction.objects.filter(pk=self.ramp.pk).update(**{**values, **overrides})
        self.ramp.refresh_from_db()

    def test_live_koywe_provisional_history(self):
        from ramps.signals import sync_unified_transaction_from_ramp
        self.koywe()
        mirror = sync_unified_transaction_from_ramp(self.ramp)
        with patch('django.core.cache.cache.add', return_value=True), patch.object(
                link, 'proven', return_value=True), patch.object(link.RampTransaction, 'save') as save:
            link.retry_missed_links()
            link.retry_missed_links()
            save.assert_not_called()
        self.ramp.refresh_from_db()
        mirror.refresh_from_db()
        self.assertEqual(self.ramp.conversion_id, self.c.pk)
        self.assertEqual(self.ramp.crypto_amount_actual, Decimal('10'))
        self.assertEqual(Decimal(mirror.amount), self.c.to_amount)
        display = self.ramp.metadata['conversion_allocation']['prior_display']
        self.assertEqual(Decimal(display['amount']), Decimal('10'))
        self.assertEqual(display['currency'], link.RAW_USDT_BSC)

    def test_koywe_preserves_conflicting_net_or_bridge(self):
        for change in (dict(final_currency='CUSD_PLUS'), dict(final_amount=Decimal('9')),
                       dict(crypto_amount_actual=Decimal('11')),
                       dict(metadata={**self.ramp.metadata, 'koywe_polygon': {'route': True}})):
            self.koywe(**change)
            self.assertEqual(link.reconcile(self.ramp.pk, historical=True, apply=True), 'unmatched')

    def test_explicit_old_order_requires_same_proof(self):
        from datetime import timedelta
        old = timezone.now() - timedelta(days=10)
        self.koywe(created_at=old, completed_at=old)
        link.Conversion.objects.filter(pk=self.c.pk).update(created_at=old + timedelta(hours=1))
        with patch.object(link, 'proven', side_effect=[False, True]):
            self.assertEqual(link.reconcile(self.ramp.pk, apply=True), 'unmatched')
            self.assertEqual(link.reconcile(self.ramp.pk, historical=True, apply=True), 'unproven')
            self.assertEqual(link.reconcile(self.ramp.pk, historical=True, apply=True), 'linked')
            self.assertEqual(link.reconcile(self.ramp.pk, historical=True, apply=True), 'unmatched')
