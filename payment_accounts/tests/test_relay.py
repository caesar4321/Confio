from copy import deepcopy
from types import SimpleNamespace
import time
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from payment_accounts.relay import RelayClient, RelayError, CHAINS, PROTOCOL_CHAINS
from payment_accounts.allbridge_next import TOKENS, NextError
from payment_accounts.relay_settlement import reconcile_relay

SENDER = '0x' + '11' * 20
RECIPIENT = '0x' + '22' * 20
DEPOSIT = '0x' + '33' * 20
REQUEST = '0x' + '44' * 32
SOURCE_HASH = '0x' + '55' * 32
DEST_HASH = '0x' + '66' * 32


def response(source='BSC:USDT', destination='POL:USDC', amount='1982000000000000000'):
    out = '1950000' if destination == 'POL:USDC' else '1950000000000000000'
    minimum = str(int(out) * 995 // 1000)
    currency = lambda token: {'chainId': CHAINS[token], 'address': TOKENS[token][0], 'decimals': TOKENS[token][1]}
    return {'requestId': REQUEST, 'details': {
        'sender': SENDER, 'recipient': RECIPIENT,
        'currencyIn': {'currency': currency(source), 'amount': amount},
        'currencyOut': {'currency': currency(destination), 'amount': out, 'minimumAmount': minimum},
        'refundCurrency': {'currency': currency(source)}},
        'steps': [{'id': 'deposit', 'kind': 'transaction', 'requestId': REQUEST, 'depositAddress': DEPOSIT,
                   'items': [{'data': {'from': SENDER, 'to': TOKENS[source][0], 'value': '0',
                     'chainId': CHAINS[source], 'data': '0xa9059cbb' + DEPOSIT[2:].rjust(64, '0') + f'{int(amount):064x}'},
                     'check': {'method': 'GET', 'endpoint': '/intents/status/v3?requestId=' + REQUEST}}]}],
        'protocol': {'v2': {'orderData': {
            'inputs': [{'payment': {'chainId': PROTOCOL_CHAINS[source], 'currency': TOKENS[source][0], 'amount': amount},
                        'refunds': [{'chainId': PROTOCOL_CHAINS[source], 'currency': TOKENS[source][0], 'recipient': SENDER}]}],
            'output': {'chainId': PROTOCOL_CHAINS[destination], 'payments': [
                {'recipient': RECIPIENT, 'currency': TOKENS[destination][0], 'minimumAmount': minimum, 'expectedAmount': out}],
                'calls': [], 'deadline': int(time.time()) + 900}, 'fees': []}}}}


class RelayTests(SimpleTestCase):
    def setUp(self):
        self.session = mock.Mock()
        self.client = RelayClient(self.session)
        self.payload = response()

    def route(self, payload=None):
        self.session.request.return_value = mock.Mock(status_code=200, json=lambda: payload or self.payload)
        return self.client.routes('BSC:USDT', 'POL:USDC', '1982000000000000000', SENDER, RECIPIENT)[0]

    def test_small_deposit_quote_is_executable_without_arbitrary_calldata(self):
        route = self.route()
        build = self.client.build(route, source_address=SENDER, destination_address=RECIPIENT)
        self.assertEqual(build['relay']['request_id'], REQUEST)
        self.assertEqual(build['tx']['contractAddress'], TOKENS['BSC:USDT'][0])
        body = self.session.request.call_args.kwargs['json']
        self.assertEqual(body['amount'], '1982000000000000000')
        self.assertEqual(body['refundTo'], SENDER)
        self.assertTrue(body['useDepositAddress'])
        self.assertNotIn('strict', body)
        self.assertNotIn('appFees', body)
        # Relay's own tolerance is amount-aware; a fixed 50 bps refused small sends.
        self.assertNotIn('slippageTolerance', body)
        self.assertFalse(self.session.request.call_args.kwargs['allow_redirects'])

    def test_reverse_small_quote(self):
        payload = response('POL:USDC', 'BSC:USDT', '2000000')
        self.session.request.return_value = mock.Mock(status_code=200, json=lambda: payload)
        route = self.client.routes('POL:USDC', 'BSC:USDT', '2000000', SENDER, RECIPIENT)[0]
        self.assertEqual(route['messenger'], 'relay')

    def test_rejects_tampered_terms(self):
        mutations = [
            lambda p: p['details'].update(recipient=DEPOSIT),
            lambda p: p['details']['currencyOut']['currency'].update(chainId=56),
            lambda p: p['details']['currencyOut']['currency'].update(address=TOKENS['BSC:USDT'][0]),
            lambda p: p['details']['currencyIn'].update(amount='1'),
            lambda p: p['details']['currencyOut'].update(minimumAmount='1'),
            lambda p: p['protocol']['v2']['orderData']['inputs'][0]['refunds'][0].update(recipient=DEPOSIT),
            lambda p: p['protocol']['v2']['orderData']['output']['payments'][0].update(recipient=DEPOSIT),
            lambda p: p['protocol']['v2']['orderData']['output'].update(calls=[{}]),
            lambda p: p['steps'][0].update(depositAddress=RECIPIENT),
            lambda p: p['steps'][0]['items'][0]['data'].update(value='1'),
            lambda p: p['steps'][0]['items'][0]['data'].update(data='0x095ea7b3' + '0'*128),
            lambda p: p['steps'][0]['items'][0]['check'].update(endpoint='https://attacker.invalid/'),
            lambda p: p['protocol']['v2']['orderData']['output'].update(deadline=1),
        ]
        for mutate in mutations:
            for shape in ('grouped', 'v3'):          # recorded v2 shape, and as /quote/v3 sends it
                with self.subTest(mutation=mutate, shape=shape):
                    payload = deepcopy(self.payload)
                    mutate(payload)
                    if shape == 'v3':
                        payload = as_v3(payload, 'open')
                    with self.assertRaises(NextError):
                        self.route(payload)

    def test_an_untampered_v3_answer_routes(self):
        self.assertEqual(self.route(as_v3(deepcopy(self.payload), 'open'))['relay']['steps'][0]['depositAddressType'], 'open')

    def shaped(self, amount, out, minimum, source='BSC:USDT', destination='POL:USDC'):
        """A quote whose input and output are consistent with each other."""
        payload = response(source, destination, amount)
        payload['details']['currencyOut'].update(amount=str(out), minimumAmount=str(minimum))
        payload['protocol']['v2']['orderData']['output']['payments'][0].update(
            expectedAmount=str(out), minimumAmount=str(minimum))
        self.session.request.return_value = mock.Mock(status_code=200, json=lambda: payload)
        return self.client.routes(source, destination, amount, SENDER, RECIPIENT)[0]

    def test_accepts_relays_amount_aware_tier_on_small_sends(self):
        # Live tiers on 2026-09-15: 335 bps at $2, 409 bps at $1. A fixed 0.5%
        # clamp rejected both; the dollar-denominated ceiling accepts them.
        for amount, out, bps in [('1982000000000000000', 1947372, 335),
                                 ('1000000000000000000', 913213, 409)]:
            with self.subTest(out=out, bps=bps):
                self.assertIsNotNone(self.shaped(amount, out, out - out * bps // 10000))

    def test_rejects_deterioration_above_the_confio_ceiling(self):
        # Floor binds between ~$1.50 and ~$6: $0.15 allowed, $0.25 refused.
        amount = '1982000000000000000'
        self.assertIsNotNone(self.shaped(amount, 1950000, 1950000 - 150000))
        with self.assertRaisesRegex(RelayError, 'allowed slippage'):
            self.shaped(amount, 1950000, 1950000 - 250000)

    def test_bps_ceiling_binds_on_larger_sends(self):
        # At $100 the 250 bps term ($2.50) is the binding limit, not the floor.
        amount = '100000000000000000000'
        self.assertIsNotNone(self.shaped(amount, 100_000000, 98_000000))
        with self.assertRaisesRegex(RelayError, 'allowed slippage'):
            self.shaped(amount, 100_000000, 97_000000)

    def test_dollar_floor_cannot_disable_the_ceiling_on_small_sends(self):
        # $0.15 is 15.7% of a $1 output, so the floor alone authorized almost
        # anything exactly where it applies. The 10% cap is what binds here.
        amount = '1000000000000000000'
        self.assertIsNotNone(self.shaped(amount, 913213, 913213 - 91321))
        with self.assertRaisesRegex(RelayError, 'allowed slippage'):
            self.shaped(amount, 913213, 913213 - 91322)

    def test_rejects_a_route_that_destroys_the_amount(self):
        # Relay prices tiny routes it cannot serve (observed $0.05 -> $0.0031)
        # rather than returning AMOUNT_TOO_LOW. 11.5% at $0.75 is legitimate.
        amount = '1000000000000000000'
        self.assertIsNotNone(self.shaped(amount, 760000, 760000))
        with self.assertRaisesRegex(RelayError, 'muy pequeño'):
            self.shaped(amount, 740000, 740000)

    def test_cost_backstop_covers_the_reverse_direction(self):
        out = 740000000000000000
        with self.assertRaisesRegex(RelayError, 'muy pequeño'):
            self.shaped('1000000', out, out, source='POL:USDC', destination='BSC:USDT')

    def test_cost_backstop_applies_to_authorized_minimum_not_expected(self):
        with self.assertRaisesRegex(RelayError, 'muy pequeño'):
            self.shaped('1000000000000000000', 760000, 740000)

    def test_safe_structured_error(self):
        self.session.request.return_value = mock.Mock(status_code=400, json=lambda: {'errorCode': 'AMOUNT_TOO_LOW', 'message': SENDER})
        with self.assertRaisesRegex(RelayError, 'too low') as caught:
            self.client.status(REQUEST)
        self.assertEqual(caught.exception.status_code, 400)
        self.assertNotIn(SENDER, str(caught.exception))

    def test_status_request_id_cannot_supply_url(self):
        with self.assertRaises(RelayError):
            self.client.status('https://attacker.invalid')
        self.session.request.assert_not_called()


class RelaySettlementTests(SimpleTestCase):
    def setUp(self):
        self.transfer = SimpleNamespace(quote=SimpleNamespace(source_token_id='BSC:USDT', destination_token_id='POL:USDC',
            source_address=SENDER, destination_address=RECIPIENT, amount_units=str(2*10**18)),
            binding={'request_id': REQUEST}, source_tx_hash=SOURCE_HASH,
            amount_out_min='1900000', status='bridging', failure_code='', deadline=int(time.time()) + 600)
        self.status = {'status': 'success', 'originChainId': 56, 'destinationChainId': 137,
                       'inTxHashes': [SOURCE_HASH], 'txHashes': [DEST_HASH]}
        self.client = mock.Mock()
        self.client.status.return_value = self.status

    def collection_fixture(self):
        from .test_bridge_execution import receipt
        self.transfer.deposit_address = DEPOSIT
        self.transfer.funding_mode = 'wallet'
        depository = '0x' + '77' * 20
        self.transfer.binding['response'] = {'protocol': {'v2': {'paymentDetails': {
            'chainId': 'bnb', 'currency': TOKENS['BSC:USDT'][0],
            'amount': self.transfer.quote.amount_units, 'depository': depository}}}}
        self.status['inTxHashes'] = [REQUEST]
        funding = receipt('BSC:USDT', DEPOSIT, 2*10**18)
        collection = receipt('BSC:USDT', depository, 2*10**18)
        funding.update(blockNumber='0x10', transactionIndex='0x1')
        collection.update(blockNumber='0x10', transactionIndex='0x2')
        funding['logs'][0]['topics'][1] = '0x' + SENDER[2:].rjust(64, '0')
        collection['logs'][0]['topics'][1] = '0x' + DEPOSIT[2:].rjust(64, '0')
        return [funding, collection, receipt('POL:USDC', RECIPIENT, 1934823)]

    def test_collection_hash_proves_deposit_delivery(self):
        receipts = self.collection_fixture()
        with mock.patch('payment_accounts.relay_settlement.chain.final_receipt', side_effect=receipts):
            reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'delivered')
        self.assertEqual(self.transfer.actual_out_units, '1934823')
        self.assertEqual(self.transfer.binding['settlement_evidence']['origin_transaction_hashes'], [REQUEST])

    def refund_fixture(self, returned):
        """A Relay refund landing back in the user's own wallet."""
        from .test_bridge_execution import receipt
        receipts = self.collection_fixture()
        self.status['status'] = 'refund'
        receipts[2] = receipt('BSC:USDT', SENDER, returned)
        return receipts

    def test_refund_net_of_gas_is_complete_not_a_review(self):
        # The live refund on 2026-09-15 returned 1.947534 of 1.982 USDT. Relay
        # documents that gas is deducted, so exact equality never holds and
        # every refund used to land in needs_review, which blocks the wallet.
        returned = 2 * 10**18 - 34465742240440549
        with mock.patch('payment_accounts.relay_settlement.chain.final_receipt',
                        side_effect=self.refund_fixture(returned)):
            reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'refunded')
        self.assertEqual(self.transfer.failure_code, 'relay_refunded')

    def test_short_refund_still_requires_review(self):
        # $0.30 missing is beyond any refund gas; a human still looks at it.
        with mock.patch('payment_accounts.relay_settlement.chain.final_receipt',
                        side_effect=self.refund_fixture(2 * 10**18 - 3 * 10**17)):
            reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'needs_review')
        self.assertEqual(self.transfer.failure_code, 'relay_refund_amount_mismatch')

    def test_zero_received_is_never_a_complete_refund(self):
        self.transfer.quote.amount_units = str(10**17)
        self.status['status'] = 'refund'
        with mock.patch('payment_accounts.relay_settlement._source_evidence', return_value=True), \
             mock.patch('payment_accounts.relay_settlement.chain.final_receipt', return_value={}), \
             mock.patch('payment_accounts.relay_settlement.chain.received_units', return_value=0):
            reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'needs_review')

    def test_refund_larger_than_the_deposit_requires_review(self):
        with mock.patch('payment_accounts.relay_settlement.chain.final_receipt',
                        side_effect=self.refund_fixture(2 * 10**18 + 1)):
            reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'needs_review')

    def test_collection_rejects_unrelated_or_wrong_amount_receipts(self):
        for kind in ('sender', 'recipient', 'token', 'amount', 'earlier', 'funding'):
            with self.subTest(kind=kind):
                receipts = self.collection_fixture()
                log = receipts[1]['logs'][0]
                if kind == 'sender':
                    log['topics'][1] = '0x' + SENDER[2:].rjust(64, '0')
                elif kind == 'recipient':
                    log['topics'][2] = '0x' + SENDER[2:].rjust(64, '0')
                elif kind == 'token':
                    log['address'] = SENDER
                elif kind == 'amount':
                    log['data'] = '0x' + f'{1:064x}'
                elif kind == 'earlier':
                    receipts[1]['transactionIndex'] = '0x0'
                else:
                    receipts[0]['logs'][0]['data'] = '0x' + f'{1:064x}'
                with mock.patch('payment_accounts.relay_settlement.chain.final_receipt', side_effect=receipts):
                    with self.assertRaises(RelayError):
                        reconcile_relay(self.transfer, client=self.client)

    def test_collection_waits_for_finality(self):
        receipts = self.collection_fixture()
        with mock.patch('payment_accounts.relay_settlement.chain.final_receipt', side_effect=[receipts[0], None]):
            reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'bridging')

    def test_collection_binding_cannot_change_token_chain_amount_or_depository(self):
        for key, value in [('chainId', 'polygon'), ('currency', SENDER), ('amount', '1'), ('depository', '0x'+'00'*20)]:
            self.collection_fixture()
            self.transfer.binding['response']['protocol']['v2']['paymentDetails'][key] = value
            with mock.patch('payment_accounts.relay_settlement.chain.final_receipt') as rpc:
                with self.assertRaises(RelayError):
                    reconcile_relay(self.transfer, client=self.client)
                rpc.assert_not_called()

    @mock.patch('payment_accounts.relay_settlement.chain.received_units', return_value=1950000)
    @mock.patch('payment_accounts.relay_settlement.chain.final_receipt', return_value={'finalized': True})
    def test_delivery_requires_receipt(self, receipt, units):
        reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'delivered')
        self.assertEqual(self.transfer.actual_out_units, '1950000')
        units.assert_called_once_with({'finalized': True}, 'POL:USDC', RECIPIENT)

    @mock.patch('payment_accounts.relay_settlement.chain.final_receipt', return_value=None)
    def test_success_without_final_receipt_is_not_delivery(self, receipt):
        reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'bridging')

    @mock.patch('payment_accounts.relay_settlement.chain.final_receipt', return_value=None)
    def test_success_without_receipt_eventually_requires_review(self, receipt):
        self.transfer.deadline = int(time.time()) - 3601
        reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'needs_review')
        self.assertEqual(self.transfer.failure_code, 'relay_settlement_delayed')

    def test_unavailable_status_retries_then_requires_review(self):
        self.client.status.side_effect = RelayError('Relay is temporarily unavailable')
        with self.assertRaises(RelayError):
            reconcile_relay(self.transfer, client=self.client)
        self.transfer.deadline = int(time.time()) - 3601
        reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'needs_review')
        self.assertEqual(self.transfer.failure_code, 'relay_settlement_delayed')

    @mock.patch('payment_accounts.relay_settlement.chain.final_receipt', side_effect=NextError('Bridge RPC unavailable'))
    def test_unavailable_destination_rpc_eventually_requires_review(self, receipt):
        self.transfer.deadline = int(time.time()) - 3601
        reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'needs_review')

    def test_wrong_source_or_chain_or_duplicate_hash_is_rejected(self):
        for change in ({'inTxHashes': [DEST_HASH]}, {'destinationChainId': 56}, {'txHashes': [DEST_HASH, DEST_HASH]}):
            self.client.status.return_value = dict(self.status, **change)
            with self.assertRaises(RelayError):
                reconcile_relay(self.transfer, client=self.client)

    @mock.patch('payment_accounts.relay_settlement.chain.received_units', return_value=1)
    @mock.patch('payment_accounts.relay_settlement.chain.final_receipt', return_value={'finalized': True})
    def test_small_delivery_requires_review(self, receipt, units):
        reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'needs_review')

    @mock.patch('payment_accounts.relay_settlement.chain.received_units', return_value=2*10**18)
    @mock.patch('payment_accounts.relay_settlement.chain.final_receipt', return_value={'finalized': True})
    def test_full_refund_requires_origin_receipt(self, receipt, units):
        self.status['status'] = 'refund'
        reconcile_relay(self.transfer, client=self.client)
        self.assertEqual(self.transfer.status, 'refunded')
        units.assert_called_once_with({'finalized': True}, 'BSC:USDT', SENDER)


@override_settings(PAYMENT_BRIDGE_QUOTES_ENABLED=True, PAYMENT_BRIDGE_BSC_ENABLED=True,
                   PAYMENT_BRIDGE_POLYGON_ENABLED=True, INFINIA_PAYMENT_ACCOUNTS_ENABLED=True,
                   CUSD_PLUS_7702_ENABLED=True)
class RelayIntegrationTests(TestCase):
    def setUp(self):
        from .test_bridge import BridgeQuoteTests
        BridgeQuoteTests.setUp(self)
        self.session = mock.Mock()
        self.relay = RelayClient(self.session)
        self.session.request.side_effect = lambda method, *args, **kwargs: mock.Mock(
            status_code=200, json=lambda: response() if method == 'POST' else {'status': 'waiting'})

    @override_settings(CUSD_VAULT_ADDRESS=SENDER)
    def test_bridge_redemption_is_owned_but_unrelated_deposits_are_not(self):
        from cusd_plus.tasks import _source_row_covers, _system_addresses
        from payment_accounts.models import PaymentBridgeTransfer
        self.test_quote_and_prepare_use_relay_and_retry_never_requotes()
        transfer = PaymentBridgeTransfer.objects.get(source_tx_hash=SOURCE_HASH)
        self.assertIn(SENDER.lower(), _system_addresses())
        self.assertTrue(_source_row_covers(SOURCE_HASH, transfer.quote.source_address))
        self.assertFalse(_source_row_covers(SOURCE_HASH, DEPOSIT))
        self.assertFalse(_source_row_covers(REQUEST, transfer.quote.source_address))
        transfer.funding_mode = 'infinia'
        transfer.save(update_fields=['funding_mode'])
        self.assertFalse(_source_row_covers(SOURCE_HASH, transfer.quote.source_address))

    @override_settings(CUSD_VAULT_ADDRESS=DEPOSIT)
    def test_existing_false_deposit_is_corrected_idempotently_without_balance_changes(self):
        from decimal import Decimal
        from cusd_plus.tasks import repair_payment_bridge_deposit
        from payment_accounts.models import PaymentBridgeTransfer
        from send.models import SendTransaction
        from notifications.models import Notification
        from users.models_unified import UnifiedTransactionTable
        from .test_bridge_execution import receipt
        self.test_quote_and_prepare_use_relay_and_retry_never_requotes()
        transfer = PaymentBridgeTransfer.objects.get(source_tx_hash=SOURCE_HASH)
        row = SendTransaction.all_objects.create(transaction_hash=SOURCE_HASH,
            sender_type='external', sender_address=DEPOSIT, recipient_address=SENDER,
            recipient_user=self.owner.user, token_type='USDT', amount=Decimal('1.982'),
            status='CONFIRMED')
        notice = Notification.objects.create(user=self.owner.user,
            notification_type='SEND_FROM_EXTERNAL', title='Depósito recibido', message='Original',
            related_object_type='SendTransaction', related_object_id=str(row.internal_id),
            data={'tx_hash': SOURCE_HASH, 'sender_address': DEPOSIT,
                  'recipient_address': SENDER, 'pending_auto_mint': True})
        # A real outside deposit with the same tx is not enough to repair it.
        repair_payment_bridge_deposit(transfer, receipt('BSC:USDT', SENDER, 1982000000000000000, sender=RECIPIENT))
        row.refresh_from_db()
        self.assertIsNone(row.deleted_at)
        valid = receipt('BSC:USDT', SENDER, 1982000000000000000, sender=DEPOSIT)
        repair_payment_bridge_deposit(transfer, valid)
        row.refresh_from_db(); notice.refresh_from_db()
        self.assertIsNotNone(row.deleted_at)
        self.assertEqual(row.amount, Decimal('1.982'))
        self.assertFalse(UnifiedTransactionTable.objects.filter(send_transaction=row, deleted_at__isnull=True).exists())
        self.assertEqual(notice.notification_type, 'CONVERSION_COMPLETED')
        self.assertFalse(notice.data['pending_auto_mint'])
        self.assertIsNone(notice.related_object_id)
        self.assertEqual(notice.data['corrected_deposit_notice']['message'], 'Original')
        stamp = row.deleted_at
        repair_payment_bridge_deposit(transfer, valid)
        row.refresh_from_db(); notice.refresh_from_db()
        self.assertEqual(row.deleted_at, stamp)
        self.assertEqual(notice.data['corrected_deposit_notice']['message'], 'Original')

    def test_quote_and_prepare_use_relay_and_retry_never_requotes(self):
        from payment_accounts.bridge import quote_provider_funding
        from payment_accounts.bridge_execution import prepare_bridge
        with mock.patch('payment_accounts.bridge_routing.RelayClient', return_value=self.relay):
            quote = quote_provider_funding(confio_account=self.owner,
                funding_instruction_id=self.instruction.internal_id, amount='1.982', request_id=self.request_id)
        self.assertEqual(quote.routes[0]['messenger'], 'relay')
        with mock.patch('payment_accounts.bridge_execution.chain.require_chain'), \
             mock.patch('payment_accounts.bridge_execution.funding_calls', return_value=([], {})):
            transfer = prepare_bridge(self.owner, quote.internal_id, client=self.relay)
            self.assertEqual(transfer.deposit_address, DEPOSIT)
            self.assertEqual(transfer.binding['provider'], 'relay')
            self.assertEqual(transfer.binding['request_id'], REQUEST)
            self.assertEqual(len(transfer.calls), 1)
            self.assertEqual(transfer.calls[0]['to'], TOKENS['BSC:USDT'][0])
            count = self.session.request.call_count
            self.assertEqual(prepare_bridge(self.owner, quote.internal_id, client=self.relay).pk, transfer.pk)
            self.assertEqual(self.session.request.call_count, count)
        from payment_accounts.bridge_execution import reconcile_bridge
        from .test_bridge_execution import receipt
        transfer.source_tx_hash, transfer.status = SOURCE_HASH, 'submitted'
        transfer.save(update_fields=['source_tx_hash', 'status'])
        status_client = mock.Mock()
        status_client.status.return_value = {'status': 'success', 'originChainId': 56,
            'destinationChainId': 137, 'inTxHashes': [SOURCE_HASH], 'txHashes': [DEST_HASH]}
        with mock.patch('payment_accounts.relay_settlement.RelayClient', return_value=status_client), \
             mock.patch('payment_accounts.bridge_execution.chain.final_receipt', side_effect=[
                 receipt('BSC:USDT', DEPOSIT, int(quote.amount_units)),
                 receipt('POL:USDC', RECIPIENT, 1950000)]):
            reconcile_bridge(transfer)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, 'delivered')
        self.assertEqual(transfer.binding['settlement_evidence']['transaction_hashes'], [DEST_HASH])
        self.assertEqual(transfer.actual_out_units, '1950000')
        self.assertIsNone(transfer.provider_credit_id)  # Receipt is not an Infinia ledger credit.

    def test_default_router_does_not_call_next(self):
        from payment_accounts.bridge_routing import quote_routes
        with mock.patch('payment_accounts.bridge_routing.RelayClient', return_value=self.relay), \
             mock.patch('payment_accounts.allbridge_next.NextClient') as old:
            self.assertEqual(quote_routes('BSC:USDT', 'POL:USDC', '1982000000000000000', SENDER, RECIPIENT)[0]['messenger'], 'relay')
            old.assert_not_called()


def as_v3(payload, deposit_type='strict'):
    """A grouped answer as /quote/v3 sends it: flat steps, the address as an object."""
    steps = []
    for step in payload['steps']:
        outer = {k: v for k, v in step.items() if k not in ('items', 'requestId', 'depositAddress')}
        deposit = step.get('depositAddress')
        for item in step['items']:
            steps.append({**outer, **item, 'depositAddress': deposit and {
                'address': deposit, 'type': deposit_type, 'recoveryAddress': None}})
    return dict(payload, steps=steps)


def exact_output_response(output='198200000', paid='199206843004229380792', deposit_type='strict'):
    """Relay's EXACT_OUTPUT shape (live 2026-11-13): the output is fixed,
    minimum == expected, and Relay names the input."""
    payload = response(amount=paid)
    payload['details']['currencyOut'].update(amount=output, minimumAmount=output)
    payload['protocol']['v2']['orderData']['output']['payments'][0].update(
        minimumAmount=output, expectedAmount=output)
    return as_v3(payload, deposit_type)


class RelayExactOutputTests(SimpleTestCase):
    def setUp(self):
        self.session = mock.Mock()
        self.client = RelayClient(self.session)

    def route(self, payload):
        self.session.request.return_value = mock.Mock(status_code=200, json=lambda: payload)
        return self.client.routes('BSC:USDT', 'POL:USDC', '198200000', SENDER, RECIPIENT, exact_output=True)[0]

    def test_an_open_address_is_refused_for_an_exact_output(self):
        with self.assertRaisesRegex(RelayError, 'reusable'):
            self.route(exact_output_response(deposit_type='open'))

    def test_deposit_is_relays_input_for_the_exact_output(self):
        route = self.route(exact_output_response())
        body = self.session.request.call_args.kwargs['json']
        self.assertEqual(body['tradeType'], 'EXACT_OUTPUT')
        self.assertEqual(body['amount'], '198200000')
        self.assertTrue(body['strict'])
        self.assertTrue(body['useDepositAddress'])
        self.assertEqual(route['amount'], '199206843004229380792')
        self.assertEqual(route['exactOutput'], '198200000')
        build = self.client.build(route, source_address=SENDER, destination_address=RECIPIENT)
        self.assertEqual(build['amountOutMin'], '198200000')

    def test_exact_input_quotes_stay_exact_input(self):
        self.session.request.return_value = mock.Mock(status_code=200, json=lambda: response())
        self.client.routes('BSC:USDT', 'POL:USDC', '1982000000000000000', SENDER, RECIPIENT)
        body = self.session.request.call_args.kwargs['json']
        self.assertEqual(body['tradeType'], 'EXACT_INPUT')
        self.assertNotIn('strict', body)

    def test_rejects_an_output_that_is_not_exact(self):
        for mutate in [
            lambda p: p['details']['currencyOut'].update(minimumAmount='198100000'),
            lambda p: p['details']['currencyOut'].update(amount='198100000', minimumAmount='198100000'),
            lambda p: p['protocol']['v2']['orderData']['output']['payments'][0].update(minimumAmount='1'),
            lambda p: p['protocol']['v2']['orderData']['inputs'][0]['payment'].update(amount='1'),
            lambda p: p['details']['currencyIn'].update(amount='0199206843004229380792'),
        ]:
            payload = exact_output_response()
            mutate(payload)
            with self.subTest(mutate=mutate), self.assertRaises(RelayError):
                self.route(payload)

    def test_rejects_an_input_beyond_the_cost_ceiling(self):
        with self.assertRaises(RelayError):
            self.route(exact_output_response(paid='270000000000000000000'))

    def test_build_rejects_a_swapped_input(self):
        route = self.route(exact_output_response())
        route['amount'] = '198200000000000000000'
        with self.assertRaises(RelayError):
            self.client.build(route, source_address=SENDER, destination_address=RECIPIENT)

    def test_exact_output_requires_a_deposit_address(self):
        with self.assertRaises(RelayError):
            self.client.quote('BSC:USDT', 'POL:USDC', '198200000', source_address=SENDER,
                              destination_address=RECIPIENT, exact_output=True)


class QuoteV3Tests(SimpleTestCase):
    """/quote/v3 answers are regrouped into the shape validators and released apps read."""

    @staticmethod
    def flat():
        return {'requestId': REQUEST, 'steps': [
            {'id': 'approve', 'kind': 'transaction', 'status': 'incomplete', 'data': {'to': '0x1'}},
            {'id': 'approve', 'kind': 'transaction', 'status': 'incomplete', 'data': {'to': '0x2'}},
            {'id': 'deposit', 'kind': 'transaction', 'status': 'incomplete', 'data': {'to': '0x3'},
             'depositAddress': {'address': DEPOSIT, 'type': 'strict', 'recoveryAddress': None},
             'depositAddressId': 'id-1', 'check': {'method': 'GET', 'endpoint': '/intents/status/v3?requestId=' + REQUEST}},
        ]}

    def test_flat_steps_are_grouped(self):
        from payment_accounts.relay import grouped_steps
        steps = grouped_steps(self.flat())['steps']
        self.assertEqual([s['id'] for s in steps], ['approve', 'deposit'])
        self.assertEqual([i['data']['to'] for i in steps[0]['items']], ['0x1', '0x2'])
        deposit = steps[1]
        self.assertEqual((deposit['requestId'], deposit['depositAddress'], deposit['depositAddressType']),
                         (REQUEST, DEPOSIT, 'strict'))
        self.assertEqual(deposit['items'], [{'status': 'incomplete', 'data': {'to': '0x3'},
                                             'check': {'method': 'GET', 'endpoint': '/intents/status/v3?requestId=' + REQUEST}}])

    def test_grouped_answer_passes_through(self):
        from payment_accounts.relay import grouped_steps
        grouped = response()
        self.assertIs(grouped_steps(grouped), grouped)

    def test_quote_posts_v3_and_validates_the_grouped_answer(self):
        flat = deepcopy(response())
        step = flat['steps'][0]
        item = step.pop('items')[0]
        step.pop('requestId')
        step.update(item, depositAddress={'address': DEPOSIT, 'type': 'open'})
        client = RelayClient()
        with mock.patch.object(client, '_request', return_value=flat) as request:
            result = client.quote('BSC:USDT', 'POL:USDC', '1982000000000000000', source_address=SENDER,
                                  destination_address=RECIPIENT, deposit_address=True)
        self.assertEqual(request.call_args.args[:2], ('POST', '/quote/v3'))
        self.assertNotIn('protocolVersion', request.call_args.kwargs['body'])
        self.assertEqual(result['steps'][0]['depositAddress'], DEPOSIT)

    def test_contract_funding_refuses_an_open_address(self):
        from payment_accounts.contract_funding import OneTimeDepositRelay
        open_answer = self.flat()
        open_answer['steps'][2]['depositAddress']['type'] = 'open'
        client = OneTimeDepositRelay()
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=open_answer) as request:
            with self.assertRaisesRegex(RelayError, 'reusable'):
                client.post_quote({'amount': '1'})
        self.assertTrue(request.call_args.kwargs['body']['strict'])
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=self.flat()):
            self.assertEqual(client.post_quote({'amount': '1'})['steps'][1]['depositAddressType'], 'strict')

    def test_contract_funding_refuses_a_deposit_address_without_its_type(self):
        from payment_accounts.contract_funding import OneTimeDepositRelay
        untyped = self.flat()
        del untyped['steps'][2]['depositAddress']['type']
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=untyped):
            with self.assertRaisesRegex(RelayError, 'reusable'):
                OneTimeDepositRelay().post_quote({'amount': '1'})

    def test_two_deposit_addresses_are_refused(self):
        from payment_accounts.relay import RelayTermsRefused
        answer = self.flat()
        second = deepcopy(answer['steps'][2])
        second['depositAddress']['address'] = RECIPIENT
        second['depositAddressId'] = 'id-2'
        answer['steps'].append(second)
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer), \
             mock.patch('payment_accounts.relay.ops_alert'):
            with self.assertRaises(RelayTermsRefused) as refused:
                RelayClient().post_quote({'amount': '1', 'strict': True})
        self.assertEqual(refused.exception.reason, 'none')

    def test_a_null_deposit_address_id_does_not_stop_a_merge(self):
        from payment_accounts.relay import grouped_steps
        answer = self.flat()
        answer['steps'][0]['depositAddressId'] = answer['steps'][1]['depositAddressId'] = None
        self.assertEqual([len(s['items']) for s in grouped_steps(answer)['steps']], [2, 1])

    def test_strict_without_a_deposit_address_is_refused(self):
        from payment_accounts.relay import RelayTermsRefused
        answer = self.flat()
        del answer['steps'][2]
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer):
            with self.assertRaises(RelayTermsRefused) as refused:
                RelayClient().post_quote({'amount': '1', 'strict': True})
        self.assertEqual(refused.exception.reason, 'none')

    def test_a_strict_address_already_paid_into_is_refused(self):
        from payment_accounts.relay import RelayTermsRefused
        for field in ('depositTxHash', 'depositor'):
            answer = self.flat()
            answer['steps'][2]['depositAddress'][field] = '0x' + '77' * (32 if field == 'depositTxHash' else 20)
            with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer):
                with self.assertRaises(RelayTermsRefused) as refused:
                    RelayClient().post_quote({'amount': '1', 'strict': True})
            self.assertEqual(refused.exception.reason, 'used')

    def test_a_grouped_answer_with_another_request_id_is_refused(self):
        from payment_accounts.relay import grouped_steps
        grouped = response()
        grouped['steps'][0]['requestId'] = '0x' + '99' * 32
        with self.assertRaisesRegex(RelayError, 'request IDs differ'):
            grouped_steps(grouped)

    def test_a_grouped_answer_never_meets_strict_or_recovery(self):
        from payment_accounts.contract_funding import OneTimeDepositRelay, RecoverableRelay
        from payment_accounts.relay import RelayTermsRefused
        for client, reason in ((OneTimeDepositRelay(), 'strict'), (RecoverableRelay(recovery=SENDER), 'recovery')):
            with mock.patch('payment_accounts.relay.RelayClient._request', return_value=response()), \
                 mock.patch('payment_accounts.relay.ops_alert'):
                with self.assertRaises(RelayTermsRefused) as refused:
                    client.post_quote({'amount': '1'})
            self.assertEqual(refused.exception.reason, reason)

    def test_an_open_address_already_paid_into_is_kept_but_never_for_strict(self):
        from payment_accounts.relay import RelayTermsRefused
        answer = self.flat()
        answer['steps'][2]['depositAddress'].update(type='open', depositor='0x' + '77' * 20)
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=deepcopy(answer)):
            with self.assertLogs('payment_accounts.relay', 'INFO') as logs:
                result = RelayClient().post_quote({'amount': '1'})
        self.assertTrue(result['steps'][1]['depositAddressUsed'])
        self.assertIn('already paid into', logs.output[0])
        answer['steps'][2]['depositAddress']['type'] = 'strict'
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer), \
             mock.patch('payment_accounts.relay.ops_alert'):
            with self.assertRaises(RelayTermsRefused) as refused:
                RelayClient().post_quote({'amount': '1', 'strict': True})
        self.assertEqual(refused.exception.reason, 'used')

    def test_an_answer_without_its_signed_order_alerts(self):
        for protocol in (None, 'x', ['v2'], {'v2': 'x'}):
            answer = self.flat()
            if protocol is not None:
                answer['protocol'] = protocol
            with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer), \
                 mock.patch('payment_accounts.relay.ops_alert') as alert:
                with self.assertRaisesRegex(RelayError, 'no signed order'):
                    RelayClient().post_quote({'amount': '1', 'includeProtocolData': True})
            self.assertEqual(alert.call_args.args[1], 'protocol_v2')

    def test_a_recovery_address_nobody_asked_for_is_refused(self):
        from payment_accounts.relay import RelayTermsRefused
        for strict in (True, False):
            answer = self.flat()
            answer['steps'][2]['depositAddress'].update(type='strict' if strict else 'open', recoveryAddress=RECIPIENT)
            with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer), \
                 mock.patch('payment_accounts.relay.ops_alert'):
                with self.assertRaises(RelayTermsRefused) as refused:
                    RelayClient().post_quote({'amount': '1', 'strict': strict})
            self.assertEqual(refused.exception.reason, 'recovery')

    def test_a_step_with_its_own_deposit_address_id_is_never_merged(self):
        from payment_accounts.relay import grouped_steps
        for carrier in (0, 1):                           # on the later step, or on the earlier one
            answer = self.flat()
            answer['steps'][carrier]['depositAddressId'] = 'id-2'
            steps = grouped_steps(answer)['steps']
            self.assertEqual([(s['id'], len(s['items'])) for s in steps],
                             [('approve', 1), ('approve', 1), ('deposit', 1)])

    def test_a_step_after_a_deposit_address_is_never_merged_into_it(self):
        from payment_accounts.relay import grouped_steps
        answer = self.flat()
        answer['steps'].append(dict(answer['steps'][2], depositAddress=None, data={'to': '0x4'}))
        steps = grouped_steps(answer)['steps']
        self.assertEqual([(s['id'], len(s['items'])) for s in steps], [('approve', 2), ('deposit', 1), ('deposit', 1)])

    def test_members_never_see_relays_internals(self):
        from payment_accounts.relay import RelayRequestMismatch, RelayShapeError, RelayTermsRefused
        from payment_accounts.schema import _public_error
        for exc in (RelayShapeError('Relay returned an invalid step'), RelayRequestMismatch('x'),
                    RelayTermsRefused('Relay gave a reusable deposit address', reason='strict'),
                    RelayError('Relay request failed (UNAUTHORIZED_QUOTE)', code='UNAUTHORIZED_QUOTE', status_code=401),
                    RelayError('Relay request failed', status_code=403),
                    RelayError('Relay request failed (INVALID_REQUEST_PARAMS)', code='INVALID_REQUEST_PARAMS',
                               status_code=400)):
            self.assertEqual(_public_error(exc), 'El puente no está disponible en este momento. Inténtalo de nuevo en unos minutos.')
        from payment_accounts.relay import RelayAmountTooSmall
        for exc in (RelayAmountTooSmall('Este monto es muy pequeño para enviar en este momento.'),
                    RelayError('Relay has insufficient liquidity for this route', code='INSUFFICIENT_LIQUIDITY',
                               status_code=400)):
            self.assertEqual(_public_error(exc), str(exc))     # ordinary refusals keep their own words

    def test_a_bare_string_deposit_address_is_refused(self):
        from payment_accounts.relay import grouped_steps
        bare = self.flat()
        bare['steps'][2]['depositAddress'] = DEPOSIT
        with self.assertRaisesRegex(RelayError, 'deposit address'):
            grouped_steps(bare)

    def test_recovery_address_must_be_echoed(self):
        from payment_accounts.contract_funding import RecoverableRelay
        client = RecoverableRelay(recovery=SENDER)
        for echoed in (None, RECIPIENT):
            answer = self.flat()
            answer['steps'][2]['depositAddress']['recoveryAddress'] = echoed
            with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer):
                with self.assertRaisesRegex(RelayError, 'recovery'):
                    client.post_quote({'amount': '1'})
        answer = self.flat()
        answer['steps'][2]['depositAddress']['recoveryAddress'] = SENDER.upper().replace('0X', '0x')
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer) as request:
            client.post_quote({'amount': '1'})
        self.assertEqual(request.call_args.kwargs['body']['recoveryAddress'], SENDER)

    def test_terms_refusals_are_their_own_error(self):
        from payment_accounts.contract_funding import OneTimeDepositRelay
        from payment_accounts.relay import RelayTermsRefused
        open_answer = self.flat()
        open_answer['steps'][2]['depositAddress']['type'] = 'open'
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=open_answer):
            with self.assertRaises(RelayTermsRefused):
                OneTimeDepositRelay().post_quote({'amount': '1'})

    def test_a_malformed_step_request_id_is_a_shape_change(self):
        from payment_accounts.relay import RelayRequestMismatch, grouped_steps
        for bad in (None, '0x12', 7):
            for answer in (self.flat(), response()):
                answer['steps'][-1]['requestId'] = bad
                with self.assertRaisesRegex(RelayError, 'invalid step') as raised:
                    grouped_steps(answer)
                self.assertNotIsInstance(raised.exception, RelayRequestMismatch)

    def test_a_step_request_id_unlike_the_quotes_is_refused(self):
        from payment_accounts.relay import grouped_steps
        answer = self.flat()
        answer['steps'][2]['requestId'] = '0x' + '99' * 32
        with self.assertRaisesRegex(RelayError, 'request IDs differ'):
            grouped_steps(answer)

    def test_relay_cannot_name_our_deposit_terms(self):
        from payment_accounts.relay import RelayTermsRefused
        answer = self.flat()
        del answer['steps'][2]['depositAddress']
        answer['steps'][2].update(depositAddressType='strict', depositAddressRecovery=SENDER)
        with mock.patch('payment_accounts.relay.RelayClient._request', return_value=answer), \
             mock.patch('payment_accounts.relay.ops_alert'):
            with self.assertRaises(RelayTermsRefused) as refused:
                RelayClient().post_quote({'amount': '1', 'strict': True})
        self.assertEqual(refused.exception.reason, 'none')

    def test_a_grouped_answer_cannot_name_our_deposit_terms(self):
        from payment_accounts.relay import grouped_steps
        grouped = response()
        grouped['steps'][0]['depositAddressType'] = 'strict'
        with self.assertRaisesRegex(RelayError, 'invalid step'):
            grouped_steps(grouped)

    def test_an_answer_without_a_request_id_is_refused(self):
        from payment_accounts.relay import grouped_steps
        for bad in (None, '0x12', 42):
            answer = self.flat()
            answer['requestId'] = bad
            with self.assertRaisesRegex(RelayError, 'no request ID'):
                grouped_steps(answer)

    def test_a_step_checking_another_request_is_refused(self):
        from payment_accounts.relay import RelayRequestMismatch, grouped_steps
        answer = self.flat()
        answer['steps'][2]['check']['endpoint'] = '/intents/status/v3?requestId=0x' + '99' * 32
        with self.assertRaises(RelayRequestMismatch):
            grouped_steps(answer)

    def test_a_check_in_another_format_is_a_shape_change(self):
        from payment_accounts.relay import RelayRequestMismatch, grouped_steps
        good = '/intents/status/v3?requestId=' + REQUEST
        for check in ('/intents/status/v3', {'endpoint': '/intents/status/v4?requestId=' + REQUEST},
                      {'method': 'GET', 'endpoint': good, 'retryAfter': 5}, {'method': 'POST', 'endpoint': good},
                      {'endpoint': '/intents/status/v3?requestId=' + REQUEST + '&chainId=56'}, {'method': 'GET'}):
            answer = self.flat()
            answer['steps'][2]['check'] = check
            with self.assertRaisesRegex(RelayError, 'invalid step') as raised:
                grouped_steps(answer)
            self.assertNotIsInstance(raised.exception, RelayRequestMismatch)

    def test_a_step_without_id_or_kind_is_a_relay_error(self):
        from payment_accounts.relay import grouped_steps
        for missing in ('id', 'kind'):
            answer = self.flat()
            del answer['steps'][0][missing]
            with self.assertRaisesRegex(RelayError, 'invalid step'):
                grouped_steps(answer)

    def test_a_deposit_address_object_without_an_address_is_refused(self):
        from payment_accounts.relay import grouped_steps
        answer = self.flat()
        answer['steps'][2]['depositAddress']['address'] = None
        with self.assertRaisesRegex(RelayError, 'deposit address'):
            grouped_steps(answer)

    def test_steps_of_one_id_but_another_kind_stay_apart(self):
        from payment_accounts.relay import grouped_steps
        answer = self.flat()
        answer['steps'][1]['kind'] = 'signature'
        self.assertEqual([len(s['items']) for s in grouped_steps(answer)['steps']], [1, 1, 1])

    def test_a_partly_grouped_answer_is_refused(self):
        from payment_accounts.relay import grouped_steps
        answer = self.flat()
        answer['steps'][0]['items'] = None
        with self.assertRaisesRegex(RelayError, 'invalid step'):
            grouped_steps(answer)


_RECORDED_V3 = {}


def recorded_v3():
    """payment_accounts/tests/fixtures/relay_quote_v3.json, read once; callers get a copy."""
    if not _RECORDED_V3:
        import json
        import pathlib
        _RECORDED_V3.update(json.loads((pathlib.Path(__file__).parent / 'fixtures' / 'relay_quote_v3.json').read_text()))
    return deepcopy(_RECORDED_V3)


class RecordedQuoteV3Tests(SimpleTestCase):
    """Real /quote/v3 answers (recorded 2026-12-02) through the real validators. Our addresses are
    placeholders (0x1111…, 0x2222…) and Relay's deposit addresses were replaced (0xd0d0…–0xd4d4…,
    in the step and in the transfer calldata), as were the depositAddressIds and the requestIds
    (0xa0a0…–0xaaaa…, one per case, wherever they appear). The signed orders (protocol.v2:
    orderId, salt, signature) are Relay's own, over those placeholder parties."""

    W = '0x1111111111111111111111111111111111111111'
    R = '0x2222222222222222222222222222222222222222'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.recorded = recorded_v3()

    def answer(self, name):
        case = self.recorded[name]
        return deepcopy(case['response']), case['recorded_at'], case['request']

    def relay_client(self, cls, response, **kwargs):
        client = cls(**kwargs)
        client._request = mock.Mock(return_value=response)
        return client

    def test_bridge_deposit_address_route_builds(self):
        from payment_accounts.contract_funding import OneTimeDepositRelay
        response, at, sent = self.answer('bridge_deposit')
        client = self.relay_client(OneTimeDepositRelay, response, recovery=self.W)
        with mock.patch('time.time', return_value=at + 5):
            route = client.routes('BSC:USDT', 'POL:USDC', sent['amount'], self.W, self.R)[0]
            build = client.build(route, source_address=self.W, destination_address=self.R)
        body = client._request.call_args.kwargs['body']
        self.assertEqual(client._request.call_args.args, ('POST', '/quote/v3'))
        self.assertEqual(body, sent)
        step = route['relay']['steps'][0]
        self.assertEqual((step['depositAddressType'], step['requestId']), ('strict', response['requestId']))
        self.assertEqual(build['relay']['request_id'], response['requestId'])

    def test_bridge_open_deposit_route_builds(self):
        # The manual bridge, Koywe on-ramp, Bolivia receive and wallet-funded VE sends: no strict, an open address.
        response, at, sent = self.answer('bridge_open_deposit')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            route = client.routes('BSC:USDT', 'POL:USDC', sent['amount'], self.W, self.R)[0]
            build = client.build(route, source_address=self.W, destination_address=self.R)
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        self.assertEqual(route['relay']['steps'][0]['depositAddressType'], 'open')
        self.assertEqual(build['relay']['request_id'], response['requestId'])

    def test_polygon_open_deposit_route_builds(self):
        # Bolivia QR receive and the Koywe on-ramp: Polygon USDC in, an open address.
        response, at, sent = self.answer('polygon_open_deposit')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            route = client.routes('POL:USDC', 'BSC:USDT', sent['amount'], self.W, self.R)[0]
            build = client.build(route, source_address=self.W, destination_address=self.R)
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        self.assertEqual(route['relay']['steps'][0]['depositAddressType'], 'open')
        self.assertEqual(build['relay']['request_id'], response['requestId'])

    def test_pago_asap_contract_funded_send_takes_a_strict_address(self):
        # ramps.pagoasap_send.funding_target as an Infinia-style run: one-time address, with and
        # without a recovery address in its terms.
        from ramps import pagoasap_send, ve_send
        for recovery in (self.W, ''):
            response, at, sent = self.answer('bridge_deposit')
            if not recovery:
                response['steps'][0]['depositAddress']['recoveryAddress'] = None
            ramp = SimpleNamespace(pk=1, actor_address=self.W, metadata={ve_send.SECTION: {
                'deposit_wei': sent['amount'], 'funding_sender': '0x' + '33' * 20,
                'funding_terms': {'recovery': recovery}}})
            with override_settings(PAGOASAP_DEPOSIT_ADDRESS_POLYGON=self.R), \
                 mock.patch.object(RelayClient, '_request', return_value=response) as request, \
                 mock.patch.object(pagoasap_send, '_client'), mock.patch.object(pagoasap_send, '_require_payable'), \
                 mock.patch('time.time', return_value=at + 5):
                target = pagoasap_send.funding_target(ramp)
            body = request.call_args.kwargs['body']
            self.assertTrue(body['strict'])
            self.assertEqual(body.get('recoveryAddress'), recovery or None)
            self.assertEqual(target['deposit_address'].lower(), response['steps'][0]['depositAddress']['address'].lower())

    def test_bridge_exact_output_route_builds(self):
        response, at, sent = self.answer('bridge_exact_output')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            route = client.routes('BSC:USDT', 'POL:USDC', sent['amount'], self.W, self.R, exact_output=True)[0]
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        self.assertEqual(route['exactOutput'], sent['amount'])
        self.assertEqual(route['amount'], response['details']['currencyIn']['amount'])
        self.assertEqual(route['relay']['steps'][0]['depositAddressType'], 'strict')

    def test_polygon_permit_step_validates(self):
        from payment_accounts import polygon_return as pr
        response, at, sent = self.answer('polygon_permit')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            result = client.quote('POL:USDC', 'BSC:USDT', sent['amount'], source_address=self.W,
                                  destination_address=self.W, permit=True)
            terms = pr._permit_step(result, self.W, int(sent['amount']), at + 5)
        self.assertEqual(terms['post_body'], {'kind': 'eip3009', 'requestId': response['requestId'], 'api': 'swap'})
        result['steps'][0]['items'][0]['check']['endpoint'] += '0'
        with self.assertRaisesRegex(NextError, 'status check'):
            pr._permit_step(result, self.W, int(sent['amount']), at + 5)

    def test_perps_open_and_return_bind(self):
        from cusd_plus import perps_relay
        response, at, sent = self.answer('perps_open')
        with mock.patch('time.time', return_value=at + 5):
            client = self.relay_client(RelayClient, response)
            opened = perps_relay.quote_open(self.W, int(sent['amount']), client=client)
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        self.assertEqual(opened['request_id'], response['requestId'])
        # The quote the app authenticates (bound['raw']: steps regrouped) keeps what it reads.
        self.assertEqual((opened['raw']['requestId'], opened['raw']['protocol'], opened['raw']['details']),
                         (response['requestId'], response['protocol'], response['details']))
        response, at, sent = self.answer('perps_return')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            back = perps_relay.quote_return(self.W, int(sent['amount']), client=client)
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        # Released apps read the forwarded quote's grouped items.
        steps = {s['id']: s for s in back['raw']['steps']}
        self.assertIn('sign', steps['authorize']['items'][0]['data'])
        self.assertIn('action', steps['deposit']['items'][0]['data'])

    def test_the_app_fixture_is_what_the_server_sends(self):
        # apps/src/services/__tests__/fixtures/relayQuotesV3.json feeds the released app's own
        # checks (relayQuotesV3.test.ts): it must stay the server's real output for these answers.
        import json
        import pathlib
        from cusd_plus import perps_relay
        app = json.loads((pathlib.Path(__file__).resolve().parents[2] / 'apps' / 'src' / 'services' / '__tests__'
                          / 'fixtures' / 'relayQuotesV3.json').read_text())
        for name, quote in (('perps_open', perps_relay.quote_open), ('perps_return', perps_relay.quote_return)):
            response, at, sent = self.answer(name)
            with mock.patch('time.time', return_value=at + 5):
                bound = quote(self.W, int(sent['amount']), client=self.relay_client(RelayClient, response))
            self.assertEqual(bound['raw'], app[name]['raw'], name)
            self.assertEqual((app[name]['recordedAt'], app[name]['amount']), (at, sent['amount']))

    def test_futuros_out_quote_passes_the_spenders_rules(self):
        # BSC → HyperCore with the hyper account as recipient (not the user), as quote_out asks.
        from futuros_agent import relay as futuros
        response, at, sent = self.answer('futuros_out')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            quote = futuros.quote_out(self.W, self.R, int(sent['amount']), True, client=client)
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        self.assertEqual(quote['request_id'], response['requestId'].lower())

    def test_futuros_home_quote_authenticates(self):
        from futuros_agent import relay as futuros
        response, at, sent = self.answer('futuros_home')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            quote = futuros.quote_home(self.W, self.R, int(sent['amount']), client=client)
        self.assertEqual(client._request.call_args.args, ('POST', '/quote/v3'))
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        self.assertEqual(quote['request_id'], response['requestId'].lower())

    def test_plain_quote_regroups(self):
        # The VE send estimate: no deposit address, no permit (approve + deposit steps).
        response, at, sent = self.answer('bridge_plain')
        client = self.relay_client(RelayClient, response)
        with mock.patch('time.time', return_value=at + 5):
            result = client.quote('BSC:USDT', 'POL:USDC', sent['amount'], source_address=self.W,
                                  destination_address=self.R)
        self.assertEqual(client._request.call_args.kwargs['body'], sent)
        self.assertEqual([(s['id'], len(s['items']), s['requestId']) for s in result['steps']],
                         [('approve', 1, response['requestId']), ('deposit', 1, response['requestId'])])


class RelayOpsAlertTests(SimpleTestCase):
    def answer(self, status, payload):
        session = mock.Mock()
        session.request.return_value = mock.Mock(status_code=status, json=lambda: payload)
        return RelayClient(session)

    def test_a_401_or_403_alerts_on_mainnet_and_still_raises(self):
        for status, key, case in ((401, 'k', 'http_401_quote_v3_rejected'), (401, '', 'http_401_quote_v3_missing'),
                                  (403, 'k', 'http_403_quote_v3_rejected'), (401, 'k', 'http_401_requests_v3_rejected')):
            client = self.answer(status, {'message': 'no', 'errorCode': 'UNAUTHORIZED_QUOTE'})
            with override_settings(CONFIO_ENV='mainnet', RELAY_API_KEY=key), \
                 mock.patch('payment_accounts.relay._RUNNING_TESTS', False), \
                 mock.patch.dict('payment_accounts.relay._ALERTED', clear=True), \
                 mock.patch('payment_accounts.relay._in_background', side_effect=lambda fn: fn()), \
                 mock.patch('config.ops_alerts.send_ops_alert', side_effect=RuntimeError('telegram down')) as send:
                with self.assertRaises(RelayError) as raised:
                    if 'requests' in case:
                        client._request('GET', '/requests/v3', params={'depositAddress': SENDER})
                    else:
                        client.post_quote({'amount': '1'})
            self.assertEqual((raised.exception.status_code, raised.exception.code), (status, 'UNAUTHORIZED_QUOTE'))
            self.assertEqual(send.call_args.kwargs, {'dedupe_key': 'relay:' + case, 'dedupe_seconds': 3600})

    def test_relays_refusal_message_is_logged_masked(self):
        client = self.answer(400, {'message': '"protocolVersion" is not allowed <x>\n', 'errorCode': 'INVALID_REQUEST_PARAMS'})
        with mock.patch('payment_accounts.relay.ops_alert'), self.assertLogs('payment_accounts.relay', 'WARNING') as logs:
            with self.assertRaises(RelayError):
                client.post_quote({'amount': '1'})
        self.assertTrue(any('"protocolVersion" is not allowed ?x??' in line for line in logs.output), logs.output)

    def test_refused_quote_fields_alert_without_values(self):
        client = self.answer(400, {'message': 'Invalid params', 'errorCode': 'INVALID_REQUEST_PARAMS'})
        with mock.patch('payment_accounts.relay.ops_alert') as alert:
            with self.assertRaises(RelayError):
                client.post_quote({'amount': '123456', 'user': SENDER, 'originChainId': 56,
                                   'destinationChainId': 137, 'tradeType': 'EXACT_OUTPUT'})
        text, key = alert.call_args.args
        self.assertEqual(key, 'http_400_quote_v3_params_56_137_EXACT_OUTPUT_amount-destinationChainId-originChainId'
                              '-tradeType-user')
        self.assertIn('56→137 EXACT_OUTPUT', text)
        self.assertIn('amount, destinationChainId, originChainId, tradeType, user', text)
        self.assertNotIn('123456', text)
        self.assertNotIn(SENDER, text)

    def test_alerts_only_on_mainnet_and_never_under_tests(self):
        for env, testing in (('testnet', False), ('mainnet', True)):
            client = self.answer(401, {'errorCode': 'UNAUTHORIZED_QUOTE'})
            with override_settings(CONFIO_ENV=env, RELAY_API_KEY='k'), \
                 mock.patch('payment_accounts.relay._RUNNING_TESTS', testing), \
                 mock.patch('payment_accounts.relay._in_background') as spawn:
                with self.assertRaises(RelayError):
                    client.post_quote({'amount': '1'})
            spawn.assert_not_called()

    def test_a_terms_refusal_survives_pickling(self):
        import pickle
        from payment_accounts.relay import RelayTermsRefused
        again = pickle.loads(pickle.dumps(RelayTermsRefused('Relay gave a reusable deposit address', reason='strict')))
        self.assertEqual((type(again), str(again), again.reason),
                         (RelayTermsRefused, 'Relay gave a reusable deposit address', 'strict'))

    def test_a_permit_refusal_that_does_not_blame_the_signature_alerts(self):
        for code in ('UNAUTHORIZED', 'MISSING_AUTHORIZATION', 'PERMIT_API_KEY_REQUIRED'):
            client = self.answer(401, {'errorCode': code})
            with mock.patch('payment_accounts.relay.ops_alert') as alert:
                with self.assertRaises(RelayError):
                    client.execute_permit({'kind': 'eip3009', 'requestId': REQUEST}, '0x' + '1' * 130)
            self.assertEqual(alert.call_args.args[1], 'http_401_permits', code)

    def test_a_signature_refusal_in_any_case_is_the_members(self):
        for code in ('INVALID_SIGNATURE', 'invalid_signature', 'Unsupported_Signature'):
            client = self.answer(401, {'errorCode': code})
            with mock.patch('payment_accounts.relay.ops_alert') as alert:
                with self.assertRaises(RelayError):
                    client.execute_permit({'kind': 'eip3009', 'requestId': REQUEST}, '0x' + '1' * 130)
            alert.assert_not_called()

    def test_a_member_permit_refusal_is_not_a_key_alert(self):
        client = self.answer(401, {'errorCode': 'INVALID_SIGNATURE'})
        with override_settings(CONFIO_ENV='mainnet', RELAY_API_KEY='k'), \
             mock.patch('payment_accounts.relay._RUNNING_TESTS', False), \
             mock.patch('payment_accounts.relay.ops_alert') as alert:
            with self.assertRaises(RelayError):
                client.execute_permit({'kind': 'eip3009', 'requestId': REQUEST}, '0x' + '1' * 130)
            self.assertEqual(client.session.request.call_args.args[1], 'https://api.relay.link/execute/permits/v2')
            with self.assertRaises(RelayError):
                client.status(REQUEST)                      # /intents/status/v3 is not key-checked either
        alert.assert_not_called()

    def test_an_undelivered_alert_is_retried_within_minutes(self):
        from payment_accounts import relay
        with override_settings(CONFIO_ENV='mainnet'), mock.patch.object(relay, '_RUNNING_TESTS', False), \
             mock.patch.dict(relay._ALERTED, clear=True), \
             mock.patch.object(relay, '_in_background', side_effect=lambda fn: fn()), \
             mock.patch('config.ops_alerts.send_ops_alert', side_effect=[RuntimeError('telegram down'), True]) as send:
            relay.ops_alert('down', 'k1')
            relay.ops_alert('down', 'k1')                    # within the retry wait: not again
            with mock.patch.object(relay.time, 'monotonic', return_value=time.monotonic() + 301):
                relay.ops_alert('down', 'k1')
        self.assertEqual(send.call_count, 2)

    def test_a_thread_that_cannot_start_is_retried_within_minutes(self):
        from payment_accounts import relay
        with override_settings(CONFIO_ENV='mainnet'), mock.patch.object(relay, '_RUNNING_TESTS', False), \
             mock.patch.dict(relay._ALERTED, clear=True), \
             mock.patch.object(relay, '_in_background', side_effect=[RuntimeError("can't start new thread"), None]) as spawn:
            relay.ops_alert('down', 'k1')
            with mock.patch.object(relay.time, 'monotonic', return_value=time.monotonic() + 301):
                relay.ops_alert('down', 'k1')
        self.assertEqual(spawn.call_count, 2)

    def test_one_thread_per_key_per_hour_in_a_process(self):
        from payment_accounts import relay
        with override_settings(CONFIO_ENV='mainnet'), mock.patch.object(relay, '_RUNNING_TESTS', False), \
             mock.patch.dict(relay._ALERTED, clear=True), mock.patch.object(relay, '_in_background') as spawn:
            for _ in range(3):
                relay.ops_alert('down', 'k1')
            relay.ops_alert('down', 'k2')
            with mock.patch.object(relay.time, 'monotonic', return_value=time.monotonic() + 3601):
                relay.ops_alert('down', 'k1')
        self.assertEqual(spawn.call_count, 3)

    def test_a_shape_change_alerts(self):
        with mock.patch.object(RelayClient, '_request', return_value={'requestId': REQUEST, 'steps': [{'id': 'x'}]}), \
             mock.patch('payment_accounts.relay.ops_alert') as alert:
            with self.assertRaisesRegex(RelayError, 'invalid step'):
                RelayClient().post_quote({'amount': '1'})
        self.assertEqual(alert.call_args.args[1], 'shape')

    def test_a_request_id_mismatch_has_its_own_alert(self):
        flat = QuoteV3Tests.flat()
        flat['steps'][2]['requestId'] = '0x' + '99' * 32
        with mock.patch.object(RelayClient, '_request', return_value=flat), \
             mock.patch('payment_accounts.relay.ops_alert') as alert:
            with self.assertRaisesRegex(RelayError, 'request IDs differ'):
                RelayClient().post_quote({'amount': '1'})
        self.assertEqual(alert.call_args.args[1], 'request_id')

    def test_a_terms_refusal_alerts_once_per_reason(self):
        from payment_accounts.relay import RelayTermsRefused
        flat = QuoteV3Tests.flat()
        flat['steps'][2]['depositAddress']['type'] = 'open'
        with mock.patch.object(RelayClient, '_request', return_value=flat), \
             mock.patch('payment_accounts.relay.ops_alert') as alert:
            with self.assertRaises(RelayTermsRefused):
                RelayClient().post_quote({'amount': '1', 'strict': True, 'originChainId': 56,
                                          'destinationChainId': 137, 'tradeType': 'EXACT_OUTPUT'})
        self.assertEqual(alert.call_args.args[1], 'terms_strict')
        self.assertIn('56→137 EXACT_OUTPUT', alert.call_args.args[0])


class ExactOutputCallerTests(SimpleTestCase):
    """Koywe's off-ramp and Bolivia's QR send ask for strict: an open address reaches the person as their error."""

    W = '0x1111111111111111111111111111111111111111'

    def exact_output(self, deposit_type='strict'):
        # Recorded live with sender = recipient, as both callers price it.
        case = recorded_v3()['bridge_exact_output_self']
        response = deepcopy(case['response'])
        response['steps'][0]['depositAddress']['type'] = deposit_type
        return response, case['recorded_at'], int(case['request']['amount'])

    def recorded_request(self):
        return recorded_v3()['bridge_exact_output_self']['request']

    def open_exact_output(self):
        return self.exact_output('open')[0]

    @override_settings(BSC_SPONSOR_ADDRESS=W)
    def test_koywe_off_ramp_pricing_on_a_strict_answer(self):
        from decimal import Decimal
        from ramps import koywe_polygon
        response, at, units = self.exact_output()
        sent = self.recorded_request()
        with mock.patch.object(RelayClient, '_request', return_value=response) as _request, \
             mock.patch('time.time', return_value=at + 5):
            paid = koywe_polygon._exact_output_input(Decimal(units) / 10 ** 6)
        self.assertEqual(_request.call_args.kwargs['body'], sent)
        self.assertEqual(paid, Decimal(int(response['details']['currencyIn']['amount'])) / 10 ** 18)

    def test_bolivia_qr_send_sizing_on_a_strict_answer(self):
        from ramps import bolivia_qr_send
        response, at, units = self.exact_output()
        sent = self.recorded_request()
        with mock.patch.object(RelayClient, '_request', return_value=response) as _request, \
             mock.patch('time.time', return_value=at + 5):
            paid = bolivia_qr_send._relay_input(units, self.W)
        self.assertEqual(_request.call_args.kwargs['body'], sent)
        self.assertEqual(paid, int(response['details']['currencyIn']['amount']))

    @override_settings(BSC_SPONSOR_ADDRESS='0x' + '22' * 20)
    def test_koywe_off_ramp_refuses_an_open_address(self):
        from ramps import koywe_polygon
        from decimal import Decimal
        with mock.patch.object(RelayClient, '_request', return_value=self.open_exact_output()), \
             mock.patch('payment_accounts.relay.ops_alert') as alert:
            with self.assertRaises(koywe_polygon.KoywePolygonError) as refused:
                koywe_polygon._exact_output_input(Decimal('20'))
        self.assertEqual(str(refused.exception), koywe_polygon.ROUTE_UNAVAILABLE)
        self.assertEqual(alert.call_args.args[1], 'terms_strict')

    def test_bolivia_qr_send_refuses_an_open_address(self):
        from ramps import bolivia_qr_send
        with mock.patch.object(RelayClient, '_request', return_value=self.open_exact_output()), \
             mock.patch('payment_accounts.relay.ops_alert') as alert:
            with self.assertRaises(bolivia_qr_send.BoliviaQrError) as refused:
                bolivia_qr_send._relay_input(20_000_000, self.W)
        self.assertEqual(str(refused.exception), bolivia_qr_send.GENERIC)
        self.assertEqual(alert.call_args.args[1], 'terms_strict')
