"""Futuros for agents, server side: the instructions and their typed data, the Relay checks (against real recorded
quotes), placing an open (every refusal before money moves), the round-trip state machine, and the app's setup."""
import json
import pathlib
import time
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from eth_account import Account as EthAccount
from eth_account.messages import encode_typed_data
from eth_utils import keccak

from futuros_agent import abi, core, flow, relay
from futuros_agent.models import FuturosAgentAccount, FuturosRound, HyperEvmTx

FIXTURES = pathlib.Path(__file__).resolve().parents[2] / 'contracts/hyper_account/test/fixtures'
BOT = EthAccount.from_key('0x' + '11' * 32)
OWNER = EthAccount.from_key('0x' + '44' * 32)
OTHER = EthAccount.from_key('0x' + '55' * 32)
HYPER = '0x' + 'c1' * 20
FACTORY = '0x' + 'fa' * 20
SPENDER = '0x' + '5f' * 20
CONTRACT = '0x' + 'b2' * 20
SETTINGS = dict(HYPER_ACCOUNT_FACTORY_ADDRESS=FACTORY, FUTUROS_SPENDER_ADDRESS=SPENDER,
                HYPEREVM_RELAYER_KMS_KEY_ALIAS='test-relayer', FACE_STEP_UP_ENABLED=True)


def sign(account, kind, address, message):
    signed = account.sign_message(encode_typed_data(full_message=abi.typed(kind, address, message)))
    sig = signed.signature.hex()
    return sig if sig.startswith('0x') else '0x' + sig


def open_message(**changes):
    return {'asset': 0, 'isBuy': True, 'limitPx': 60_000 * 10 ** 8, 'sz': 18_000, 'cloid': 0,
            'nonce': int(time.time() * 1000), 'deadline': int(time.time()) + 3600, **changes}


def state(**changes):
    base = dict(exists=True, account_value_usd6=0, ntl_pos_usd6=0, withdrawable_usd6=0, spot_usdc_wei8=0,
                spot_hype_wei8=0, evm_usdc6=0, position_szi=0, traded=False, closing=False, opened_at=0,
                value_at_open_usd6=0)
    return core.AccountState(**{**base, **changes})


class AbiTests(TestCase):
    def test_typed_data_hashes_as_the_contract_does(self):
        # ConfioHyperAccount: domain "ConfioHyperAccount" v1, chain 999, the account; Grant's assets hashed as the
        # keccak of their 32-byte words (abi.encodePacked of a uint32[]).
        message = {'key': BOT.address, 'maxLeverage': 5, 'maxMargin': 1_000_000_000, 'assets': [0, 1],
                   'nonce': 7, 'deadline': 1_900_000_000}
        domain_type = keccak(text='EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)')
        domain = keccak(domain_type + keccak(text='ConfioHyperAccount') + keccak(text='1')
                        + (999).to_bytes(32, 'big') + bytes(12) + bytes.fromhex(HYPER[2:]))
        grant_type = keccak(text='Grant(address key,uint32 maxLeverage,uint64 maxMargin,uint32[] assets,uint256 nonce,'
                                 'uint64 deadline)')
        assets = keccak(b''.join(a.to_bytes(32, 'big') for a in message['assets']))
        struct = keccak(grant_type + bytes(12) + bytes.fromhex(BOT.address[2:]) + (5).to_bytes(32, 'big')
                        + (1_000_000_000).to_bytes(32, 'big') + assets + (7).to_bytes(32, 'big')
                        + (1_900_000_000).to_bytes(32, 'big'))
        expected = keccak(b'\x19\x01' + domain + struct)
        from eth_account.messages import _hash_eip191_message
        self.assertEqual(_hash_eip191_message(encode_typed_data(full_message=abi.typed('Grant', HYPER, message))),
                         expected)

    def test_a_bots_open_recovers_to_its_key_and_only_on_its_account(self):
        message = open_message()
        sig = sign(BOT, 'Open', HYPER, message)
        self.assertEqual(abi.recover('Open', HYPER, message, sig), BOT.address.lower())
        self.assertNotEqual(abi.recover('Open', '0x' + 'c2' * 20, message, sig), BOT.address.lower())
        self.assertIsNone(abi.recover('Open', HYPER, message, '0x1234'))

    def test_instructions_are_checked_field_by_field(self):
        for bad in ({**open_message(), 'extra': 1}, {**open_message(), 'isBuy': 1}, {**open_message(), 'asset': -1},
                    {**open_message(), 'sz': 2 ** 64}, {**open_message(), 'limitPx': True}):
            with self.assertRaises(ValueError):
                abi.open_message(bad)
        with self.assertRaises(ValueError):
            abi.close_message({'asset': 0, 'limitPx': 1, 'sz': 1, 'tif': 4, 'cloid': 0, 'nonce': 1, 'deadline': 1})

    def test_calls_have_the_contracts_selectors(self):
        self.assertEqual(abi.selector(f'sendHome({abi.ORDER_ABI},bytes)').hex(), '5e76e067')
        self.assertEqual(abi.open_call(open_message(), BOT.address, '0x' + '00' * 65)[:10], '0xa9595f58')
        v2 = json.loads((FIXTURES / 'open_bsc_to_hypercore.json').read_text())
        calldata = abi.pull_to_hyper_call(CONTRACT, 3, 100 * 10 ** 18, v2['orderData'], v2['orderSignature'], True)
        account, rule, out, _order, sig, first = abi.decode_pull_to_hyper(calldata)
        self.assertEqual((account, rule, out, first), (CONTRACT, 3, 100 * 10 ** 18, True))
        with self.assertRaises(ValueError):
            abi.decode_pull_to_hyper(calldata + '00')


class RelayCheckTests(TestCase):
    """The contracts' rules in Python, against the real recorded quotes (placeholder addresses 0xb5 / 0xc1)."""
    B5, C1 = '0x' + '00' * 19 + 'b5', '0x' + '00' * 19 + 'c1'

    def test_the_recorded_return_quote_passes_send_homes_rules(self):
        v2 = json.loads((FIXTURES / 'return_hyperevm_to_bsc.json').read_text())
        relay.check_home(v2, self.C1, self.B5, 100_000_000)
        with self.assertRaises(relay.QuoteRefused):
            relay.check_home(v2, self.C1, '0x' + '00' * 19 + 'b6', 100_000_000)  # another home
        with self.assertRaises(relay.QuoteRefused):
            relay.check_home(v2, self.C1, self.B5, 99_000_000)  # not all of it

    def test_the_recorded_open_quote_passes_the_spenders_rules(self):
        v2 = json.loads((FIXTURES / 'open_bsc_to_hypercore.json').read_text())
        relay.check_out(v2, self.B5, self.C1, 100 * 10 ** 18, True)
        with self.assertRaises(relay.QuoteRefused):
            relay.check_out(v2, self.B5, '0x' + '00' * 19 + 'c2', 100 * 10 ** 18, True)
        tampered = json.loads(json.dumps(v2))
        tampered['orderData']['output']['payments'][0]['recipient'] = '0x' + 'ba' * 20
        with self.assertRaises(relay.QuoteRefused):
            relay.check_out(tampered, self.B5, self.C1, 100 * 10 ** 18, True)  # the id no longer matches


@override_settings(**SETTINGS)
class Base(TestCase):
    def setUp(self):
        from agent_api.models import AgentApiKey
        from smart_account.models import SmartAccount
        from users.models import Account

        cache.clear()
        self.user = get_user_model().objects.create_user(username='futuros_owner', password='x', firebase_uid='f1')
        self.personal = Account.objects.create(user=self.user, account_type='personal', account_index=0,
                                               bsc_address=OWNER.address.lower())
        smart_row = Account.objects.create(user=self.user, account_type='smart', account_index=0,
                                           bsc_address=CONTRACT)
        self.own = SmartAccount.objects.create(owner_user=self.user, owner_account=self.personal, account=smart_row,
                                               contract_address=CONTRACT, status='active', plan='annual',
                                               paid_until=timezone.now() + timedelta(days=30))
        self.key = AgentApiKey.objects.create(user=self.user, address=BOT.address.lower())
        self.account = FuturosAgentAccount.objects.create(user=self.user, owner=OWNER.address.lower(), home=CONTRACT,
                                                          factory=FACTORY, address=HYPER, deployed=True)
        for target, kwargs in (('futuros_agent.hyperevm.enabled', {'return_value': True}),
                               ('futuros_agent.core.can_trade', {'side_effect': lambda *a: self.granted}),
                               ('futuros_agent.flow._grant_of', {'side_effect': lambda *a: (self.granted, 5, 10 ** 9)}),
                               ('futuros_agent.core.read', {'side_effect': lambda *a: self.chain}),
                               ('agent_api.products.access', {'side_effect': lambda *a: SimpleNamespace(
                                   available=True, can_open=True, message=None)}),
                               ('smart_account.purchases.standing', {'side_effect': lambda *a, **k: SimpleNamespace(
                                   code=self.standing, rule=SimpleNamespace(onchain_id=4))}),
                               ('futuros_agent.flow._schedule', {})):
            patcher = mock.patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.granted, self.standing, self.chain, self.nonce_used = True, 'pay', state(), False
        self.mark = 60_000 * 10 ** 8
        patcher = mock.patch('futuros_agent.hyperevm.eth_call', side_effect=self._eth_call)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _eth_call(self, to, data, *a, **k):
        from eth_abi import encode
        if to.endswith('0806'):
            return '0x' + encode(['uint64'], [self.mark // 10 ** 7]).hex()  # BTC: szDecimals 5
        if to.endswith('080a'):
            return '0x' + encode(['(string,uint32,uint8,uint8,bool)'], [('BTC', 1, 5, 40, False)]).hex()
        if to == HYPER and data.startswith('0x' + keccak(text='nonceUsed(address,uint256)')[:4].hex()):
            return '0x' + encode(['bool'], [self.nonce_used]).hex()
        raise AssertionError(f'unexpected eth_call {to}')

    def body(self, **changes):
        message = open_message()
        return {'client_order_id': 'f-1', 'margin_usd': '20.00', 'instruction': message,
                'signature': sign(BOT, 'Open', HYPER, message), **changes}


class PlaceOpenTests(Base):
    def test_an_open_becomes_a_round_and_nothing_moves_yet(self):
        body = self.body()
        row, created = flow.place_open(self.key, body, {}, 'req_1')
        self.assertTrue(created)
        self.assertEqual((row.state, row.margin_usdt_wei, row.asset, row.facts['rule_id']),
                         ('pulling', str(20 * 10 ** 18), 0, 4))
        again, created = flow.place_open(self.key, body, {}, 'req_2')  # the same request again
        self.assertEqual((again.pk, created), (row.pk, False))
        with self.assertRaises(flow.FuturosRefused) as ctx:  # the same id, another instruction
            flow.place_open(self.key, self.body(), {}, 'req_3')
        self.assertEqual(ctx.exception.code, 'client_order_id_reused')

    def test_every_refusal_comes_before_money_moves(self):
        message = open_message()
        cases = (
            (dict(signature=sign(OTHER, 'Open', HYPER, message), instruction=message), 'bad_instruction_signature'),
            (dict(instruction={**message, 'deadline': int(time.time()) + 60},
                  signature=sign(BOT, 'Open', HYPER, {**message, 'deadline': int(time.time()) + 60})),
             'instruction_expires_too_soon'),
            (dict(margin_usd='9.99'), 'below_minimum'),
            (dict(margin_usd='1.005'), 'bad_instruction'),
        )
        for changes, code in cases:
            with self.assertRaises(flow.FuturosRefused) as ctx:
                flow.place_open(self.key, self.body(client_order_id=f'c-{code}', **changes), {}, 'r')
            self.assertEqual(ctx.exception.code, code, changes)
        self.granted = False
        with self.assertRaises(flow.FuturosRefused) as ctx:
            flow.place_open(self.key, self.body(client_order_id='g'), {}, 'r')
        self.assertEqual(ctx.exception.code, 'key_not_granted')
        self.granted = True
        for standing, code in (('cap', 'cap_exceeded'), ('no_rule', 'futuros_rule_required'),
                               ('topup', 'insufficient_dollars')):
            self.standing = standing
            with self.assertRaises(flow.FuturosRefused) as ctx:
                flow.place_open(self.key, self.body(client_order_id=f's-{standing}'), {}, 'r')
            self.assertEqual(ctx.exception.code, code)
        self.assertFalse(FuturosRound.objects.exists())

    def test_the_keys_limits_and_the_price_band_are_checked_first(self):
        # 5x on ~US$19.40 of credit: 0.0018 BTC at 60k (US$108) is over the key's limit.
        message = open_message(sz=180_000)
        with self.assertRaises(flow.FuturosRefused) as ctx:
            flow.place_open(self.key, self.body(instruction=message, signature=sign(BOT, 'Open', HYPER, message)),
                            {}, 'r')
        self.assertEqual(ctx.exception.code, 'over_key_limit')
        message = open_message(isBuy=False, limitPx=self.mark // 20)  # a sell far under the mark
        with self.assertRaises(flow.FuturosRefused) as ctx:
            flow.place_open(self.key, self.body(instruction=message, signature=sign(BOT, 'Open', HYPER, message)),
                            {}, 'r')
        self.assertEqual(ctx.exception.code, 'price_off_market')

    def test_a_nonce_the_chain_has_used_is_refused_before_the_pull(self):
        self.nonce_used = True
        with self.assertRaises(flow.FuturosRefused) as ctx:
            flow.place_open(self.key, self.body(), {}, 'r')
        self.assertEqual(ctx.exception.code, 'nonce_used')

    def test_money_left_from_an_earlier_round_trip_goes_home_first(self):
        self.chain = state(account_value_usd6=5_000_000, traded=True)
        with self.assertRaises(flow.FuturosRefused) as ctx:
            flow.place_open(self.key, self.body(), {}, 'r')
        self.assertEqual(ctx.exception.code, 'round_in_progress')

    def test_one_live_round_per_account(self):
        flow.place_open(self.key, self.body(), {}, 'r')
        with self.assertRaises(flow.FuturosRefused) as ctx:
            flow.place_open(self.key, self.body(client_order_id='f-2'), {}, 'r')
        self.assertEqual(ctx.exception.code, 'round_in_progress')

    def test_an_unfilled_open_may_be_retried_with_a_new_signed_open(self):
        row, _ = flow.place_open(self.key, self.body(), {}, 'r')
        FuturosRound.objects.filter(pk=row.pk).update(state='unfilled', credited_usd6=19_500_000)
        message = open_message(limitPx=61_000 * 10 ** 8)
        retried, created = flow.place_open(self.key, self.body(
            client_order_id='f-2', instruction=message, signature=sign(BOT, 'Open', HYPER, message)), {}, 'r')
        self.assertEqual((retried.pk, retried.state, created), (row.pk, 'funded', False))
        self.assertEqual(retried.open_instruction['limitPx'], 61_000 * 10 ** 8)


class RoundTripTests(Base):
    """One step at a time, on what the chains say (mocked)."""

    def setUp(self):
        super().setUp()
        self.row, _ = flow.place_open(self.key, self.body(), {}, 'r')
        self.sent = []

        def send(kind, source_id, to, calldata, **kw):
            self.sent.append((kind, source_id, to, calldata[:10], kw.get('value', 0)))
            tx_hash = '0x' + format(len(self.sent), '064x')
            if kw.get('claim'):
                kw['claim'](tx_hash)
            tx = HyperEvmTx.objects.create(kind=kind, source_id=source_id, to_address=to, calldata=calldata,
                                           signed_tx_hash=tx_hash, sender='0x' + '01' * 20,
                                           nonce=len(self.sent), gas_limit=1, max_fee_wei='1', status='sent')
            return tx, True
        self.unsigned_sweep_ok = True

        def eth_call(to, data, *a, **k):
            if to == HYPER and data.startswith(abi.sweep_call()[:10]):
                if not self.unsigned_sweep_ok:
                    raise RuntimeError('execution reverted: NotAllowed')
                return '0x'
            return self._eth_call(to, data)
        for target, kwargs in (('futuros_agent.hyperevm.send', {'side_effect': send}),
                               ('futuros_agent.hyperevm.resolve', {'side_effect': lambda tx: self.tx_status}),
                               ('futuros_agent.hyperevm.signer', {'return_value': SimpleNamespace(
                                   address='0x' + '01' * 20)}),
                               ('futuros_agent.hyperevm.eth_call', {'side_effect': eth_call}),
                               ('config.ops_alerts.send_ops_alert', {}),
                               ('futuros_agent.relay.status', {'side_effect': lambda rid: {'status': self.relay}})):
            patcher = mock.patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.tx_status, self.relay = 'confirmed', 'pending'

    def step(self):
        self.row.refresh_from_db()
        return flow.advance(self.row)

    def test_the_whole_round_trip(self):
        from smart_account.models import SmartAccountRelayTx
        pull = SmartAccountRelayTx.objects.create(smart_account=self.own, kind='smart_futuros_pull',
                                                  source_id=str(self.row.internal_id), calldata='0x',
                                                  signed_tx_hash='0x' + 'ee' * 32, status='sent')
        quote = {'v2': {'orderId': '0x' + 'ab' * 32, 'orderSignature': '0x' + '00' * 65,
                        'orderData': json.loads((FIXTURES / 'open_bsc_to_hypercore.json').read_text())['orderData']},
                 'request_id': '0x' + 'cd' * 32}
        with mock.patch('futuros_agent.relay.quote_out', return_value=quote), \
                mock.patch('smart_account.relayer.send_relayer_call', return_value=(pull, True)) as pulled, \
                mock.patch('smart_account.relayer.resolve_receipt', return_value='confirmed'):
            self.assertEqual(self.step(), 'bridging')
        self.assertEqual(pulled.call_args.args[2], 'smart_futuros_pull')
        self.assertEqual(self.step(), 'bridging')  # not credited yet
        self.chain = state(account_value_usd6=19_500_000)
        self.assertEqual(self.step(), 'funded')
        self.assertEqual(self.step(), 'opening')  # the bot's Open relayed and confirmed
        self.assertEqual(self.sent[-1][:1], ('futuros_open',))
        self.chain = state(account_value_usd6=19_490_000, position_szi=18_000, ntl_pos_usd6=10_800_000, traded=True)
        self.assertEqual(self.step(), 'open')
        message = {'asset': 0, 'limitPx': 59_000 * 10 ** 8, 'sz': 18_000, 'tif': 3, 'cloid': 0,
                   'nonce': 99, 'deadline': int(time.time()) + 600}
        flow.place_close(self.key, {'instruction': message, 'signature': sign(BOT, 'Close', HYPER, message)})
        self.assertEqual(self.step(), 'closing')
        self.assertEqual(self.sent[-1][0], 'futuros_close')
        self.chain = state(account_value_usd6=19_480_000, withdrawable_usd6=19_480_000, traded=True, closing=True)
        self.assertEqual(self.step(), 'flat')
        self.tx_status = 'sent'
        self.assertEqual(self.step(), 'flat')  # first the HYPE on HyperCore for the HyperEVM step
        self.assertEqual(self.step(), 'flat')  # ... and it waits for it
        self.tx_status = 'confirmed'
        self.assertEqual(self.sent[-1][0], 'futuros_core_gas')
        self.assertEqual(self.sent[-1][4], flow.core_gas_wei())
        self.chain = state(account_value_usd6=19_480_000, withdrawable_usd6=19_480_000, spot_hype_wei8=900_000,
                           traded=True, closing=True)
        self.assertEqual(self.step(), 'sweeping')
        self.assertEqual(self.sent[-1][0], 'futuros_sweep')
        self.chain = state(evm_usdc6=19_480_000, traded=True, closing=True)
        self.assertEqual(self.step(), 'returning')
        home = {'v2': {'orderId': '0x' + 'aa' * 32, 'orderSignature': '0x' + '00' * 65,
                       'orderData': json.loads((FIXTURES / 'return_hyperevm_to_bsc.json').read_text())['orderData']},
                'request_id': '0x' + 'bb' * 32}
        with mock.patch('futuros_agent.relay.quote_home', return_value=home) as quoted:
            self.assertEqual(self.step(), 'returning')
        self.assertEqual(quoted.call_args.args, (HYPER, CONTRACT, 19_480_000))
        self.assertEqual(self.sent[-1][0], 'futuros_home')
        self.relay = 'success'
        with mock.patch('smart_account.notifications._send') as push:
            self.assertEqual(self.step(), 'done')
        self.assertIn('0,9%', push.call_args.args[2])
        self.row.refresh_from_db()
        self.assertEqual(self.row.returned_usdc6, 19_480_000)

    def test_an_ioc_that_did_not_fill_waits_for_a_retry_or_the_bots_sweep(self):
        FuturosRound.objects.filter(pk=self.row.pk).update(state='opening')
        self.chain = state(account_value_usd6=19_500_000, value_at_open_usd6=19_500_000, traded=True,
                           opened_at=int(time.time()) - 10)
        self.assertEqual(self.step(), 'opening')  # might still fill
        self.chain = state(account_value_usd6=19_500_000, value_at_open_usd6=19_500_000, traded=True,
                           opened_at=int(time.time()) - 301)
        self.assertEqual(self.step(), 'unfilled')
        sweeps = [{'nonce': n, 'deadline': int(time.time()) + 3600} for n in (5, 6)]
        with self.assertRaises(flow.FuturosRefused):
            flow.place_sweep(self.key, {'sweeps': [{'instruction': sweeps[0],
                                                    'signature': sign(OTHER, 'Sweep', HYPER, sweeps[0])}]})
        row = flow.place_sweep(self.key, {'sweeps': [{'instruction': m, 'signature': sign(BOT, 'Sweep', HYPER, m)}
                                                     for m in sweeps]})
        self.assertEqual(row.state, 'flat')
        # The unsigned sweep is refused (nothing traded): the bot's own signed Sweeps are used, one at a time.
        self.unsigned_sweep_ok = False
        self.chain = state(account_value_usd6=19_500_000, withdrawable_usd6=19_500_000, spot_hype_wei8=1, traded=True)
        self.assertEqual(self.step(), 'sweeping')
        self.assertEqual(self.sent[-1][0], 'futuros_sweep')
        self.assertEqual(len(FuturosRound.objects.get(pk=self.row.pk).facts['signed_sweeps']), 1)

    def test_a_liquidated_position_goes_home(self):
        FuturosRound.objects.filter(pk=self.row.pk).update(state='open')
        self.chain = state(account_value_usd6=2_000_000, withdrawable_usd6=2_000_000, traded=True)
        self.assertEqual(self.step(), 'flat')

    def test_a_relay_refund_on_the_way_out_ends_the_round_with_nothing_traded(self):
        FuturosRound.objects.filter(pk=self.row.pk).update(state='bridging', relay_out={'request_id': '0x' + 'cd' * 32})
        self.relay = 'refund'
        self.assertEqual(self.step(), 'failed')
        self.row.refresh_from_db()
        self.assertEqual(self.row.error_code, 'relay_refunded')

    def test_an_expired_open_waits_instead_of_being_sent(self):
        message = open_message(deadline=int(time.time()) + 30)
        FuturosRound.objects.filter(pk=self.row.pk).update(state='funded', open_instruction=message)
        self.assertEqual(self.step(), 'unfilled')
        self.assertFalse(self.sent)


@override_settings(**SETTINGS)
class SignatureTests(Base):
    def test_a_grant_is_the_owners_signature_carried_once_the_account_exists(self):
        row, typed = flow.prepare_grant(self.user, self.key.address, 5, Decimal('100'), [0, 1])
        self.assertEqual(typed['domain']['verifyingContract'].lower(), HYPER)
        self.assertEqual(typed['message']['maxMargin'], 100 * 10 ** 6)
        with self.assertRaises(flow.FuturosRefused):
            flow.submit_signature(row, sign(OTHER, 'Grant', HYPER, typed['message']))  # not the owner
        with mock.patch('futuros_agent.tasks.advance_signature.delay'):
            flow.submit_signature(row, sign(OWNER, 'Grant', HYPER, typed['message']))
        row.refresh_from_db()
        self.assertEqual(row.state, 'sent')
        sent = []
        with mock.patch('futuros_agent.hyperevm.send', side_effect=lambda *a, **k: (
                sent.append(a) or HyperEvmTx.objects.create(kind=a[0], source_id=a[1], to_address=a[2], calldata=a[3],
                                                            signed_tx_hash='0x' + '9' * 64, sender='0x' + '01' * 20,
                                                            gas_limit=1, max_fee_wei='1'), True)), \
                mock.patch('futuros_agent.hyperevm.resolve', return_value='confirmed'):
            flow.advance_signature_row(row)
        row.refresh_from_db()
        self.assertEqual((row.state, sent[0][0], sent[0][2]), ('done', 'futuros_grant', HYPER))

    def test_an_account_not_yet_deployed_is_deployed_first_from_the_large_block_deployer(self):
        FuturosAgentAccount.objects.filter(pk=self.account.pk).update(deployed=False)
        row, typed = flow.prepare_grant(self.user, self.key.address, 5, Decimal('100'), [0])
        with mock.patch('futuros_agent.tasks.advance_signature.delay'):
            flow.submit_signature(row, sign(OWNER, 'Grant', HYPER, typed['message']))
        row.refresh_from_db()
        roles = []
        with mock.patch('futuros_agent.core.has_code', return_value=False), \
                mock.patch('futuros_agent.hyperevm.send', side_effect=lambda *a, **k: (
                    roles.append((a[0], k.get('role'))) or HyperEvmTx.objects.create(
                        kind=a[0], source_id=a[1], to_address=a[2], calldata=a[3], signed_tx_hash='0x' + '8' * 64,
                        sender='0x' + '01' * 20, gas_limit=1, max_fee_wei='1'), True)), \
                mock.patch('futuros_agent.hyperevm.resolve', return_value='sent'):
            flow.advance_signature_row(row)
        self.assertEqual(roles, [('futuros_create', 'deployer')])
        row.refresh_from_db()
        self.assertEqual(row.state, 'sent')  # the Grant waits for the account


class HyperEvmRelayerTests(TestCase):
    @override_settings(HYPEREVM_RELAYER_KMS_KEY_ALIAS='a', HYPER_ACCOUNT_FACTORY_ADDRESS=FACTORY)
    def test_a_simulation_revert_sends_nothing(self):
        from futuros_agent import hyperevm
        with mock.patch('futuros_agent.hyperevm.signer', return_value=SimpleNamespace(address='0x' + '01' * 20)), \
                mock.patch('futuros_agent.hyperevm.eth_call', side_effect=RuntimeError('execution reverted')):
            with self.assertRaises(hyperevm.HyperEvmError) as ctx:
                hyperevm.send('futuros_open', 'x', HYPER, '0xdead', gas=100_000)
        self.assertEqual(ctx.exception.code, 'simulation_reverted')
        self.assertFalse(HyperEvmTx.objects.exists())

    @override_settings(HYPEREVM_RELAYER_KMS_KEY_ALIAS='a', HYPER_ACCOUNT_FACTORY_ADDRESS=FACTORY)
    def test_the_row_is_written_before_the_broadcast_and_a_second_send_finds_it(self):
        from futuros_agent import hyperevm
        signer = SimpleNamespace(address='0x' + '01' * 20,
                                 sign_typed_transaction=lambda tx: ('0xraw', '0x' + '77' * 32))
        calls = []

        def rpc(method, params):
            calls.append(method)
            return {'eth_gasPrice': hex(10 ** 8), 'eth_getTransactionCount': '0x5',
                    'eth_getBalance': hex(10 ** 18), 'eth_sendRawTransaction': '0x' + '77' * 32}[method]

        with mock.patch('futuros_agent.hyperevm.signer', return_value=signer), \
                mock.patch('futuros_agent.hyperevm.eth_call', return_value='0x'), \
                mock.patch('futuros_agent.hyperevm.rpc', side_effect=rpc):
            row, created = hyperevm.send('futuros_open', 'x', HYPER, '0xdead', gas=100_000)
            again, created_again = hyperevm.send('futuros_open', 'x', HYPER, '0xdead', gas=100_000)
        self.assertEqual((row.status, row.nonce, created, again.pk, created_again), ('sent', 5, True, row.pk, False))
        self.assertEqual(calls.count('eth_sendRawTransaction'), 1)
        with self.assertRaises(hyperevm.HyperEvmError):
            hyperevm.send('futuros_create', 'y', FACTORY, '0x', gas=hyperevm.SMALL_BLOCK_GAS + 1)


@override_settings(**SETTINGS, AGENT_API_RATE_LIMIT_PER_MINUTE=60)
class ApiEndpointTests(Base):
    """Through the URLconf and the view, with the bot's signed request (agent_api)."""

    def call(self, method, path, body=None, signer=BOT):
        from django.test import RequestFactory
        from django.urls import resolve

        from agent_api.tests.test_agent_api import sign as sign_request
        raw = b'' if body is None else json.dumps(body).encode()
        url = '/agent/v1/' + path
        header = sign_request(signer, method.upper(), url, '', raw)
        factory = getattr(RequestFactory(), method)
        request = factory(url, data=raw, content_type='application/json', HTTP_AUTHORIZATION=header) \
            if method == 'post' else factory(url, HTTP_AUTHORIZATION=header)
        match = resolve(url, urlconf='config.urls_api')
        with mock.patch('agent_api.keys.subscribed', return_value=True), \
                mock.patch('security.identity_status.has_ever_passed_kyc', return_value=True):
            response = match.func(request, *match.args, **match.kwargs)
        response.render()
        response.json = lambda: json.loads(response.content)
        return response

    def test_an_open_through_the_api(self):
        response = self.call('post', 'futuros/orders', {'action': 'open', **self.body()})
        self.assertEqual(response.status_code, 202, response.content)
        data = response.json()
        self.assertEqual((data['state'], data['fee_bps_each_way'], data['hyper_account']), ('pulling', 90, HYPER))
        listed = self.call('get', 'futuros/orders').json()['rounds']
        self.assertEqual([r['id'] for r in listed], [data['id']])
        self.assertEqual(self.call('get', f"futuros/orders/{data['id']}").json()['client_order_id'], 'f-1')

    def test_the_api_refuses_with_the_flows_codes(self):
        response = self.call('post', 'futuros/orders', {'action': 'open', **self.body(margin_usd='5.00')})
        self.assertEqual((response.status_code, response.json()['error']['code']), (400, 'below_minimum'))
        response = self.call('post', 'futuros/orders', {'action': 'teleport'})
        self.assertEqual(response.json()['error']['code'], 'bad_order')
        response = self.call('post', 'futuros/orders', {'action': 'close', 'extra': 1})
        self.assertEqual(response.json()['error']['code'], 'bad_order')
        response = self.call('post', 'futuros/orders', {'action': 'close', 'instruction': {}, 'signature': '0x'})
        self.assertEqual(response.json()['error']['code'], 'no_open_round')


class AuditFixTests(RoundTripTests):
    """The server side's first audit (2026-11-29)."""

    def test_the_whole_round_trip(self):  # covered in the parent
        pass

    def test_an_ioc_that_did_not_fill_waits_for_a_retry_or_the_bots_sweep(self):
        pass

    def test_a_liquidated_position_goes_home(self):
        pass

    def test_a_relay_refund_on_the_way_out_ends_the_round_with_nothing_traded(self):
        pass

    def test_an_expired_open_waits_instead_of_being_sent(self):
        pass

    def test_a_total_loss_ends_the_round_trip_on_chain_and_here(self):
        FuturosRound.objects.filter(pk=self.row.pk).update(state='flat')
        self.chain = state(account_value_usd6=300_000, traded=True)  # 30 cents left
        self.assertEqual(self.step(), 'flat')  # seen empty once: seen again a minute later
        facts = FuturosRound.objects.get(pk=self.row.pk).facts
        FuturosRound.objects.filter(pk=self.row.pk).update(facts={**facts, 'empty_seen_at': int(time.time()) - 61})
        self.assertEqual(self.step(), 'flat')  # endRoundTrip sent
        self.assertEqual(self.sent[-1][0], 'futuros_end')
        with mock.patch('smart_account.notifications._send') as push:
            self.assertEqual(self.step(), 'done')  # once it is confirmed
        self.assertIn('pérdida total', push.call_args.args[2])

    def test_a_refund_back_here_is_quoted_again_not_looped(self):
        tx = HyperEvmTx.objects.create(kind='futuros_home', source_id=f'{self.row.internal_id}:1', to_address=HYPER,
                                       calldata='0x', signed_tx_hash='0x' + '4' * 64, sender='0x' + '01' * 20,
                                       gas_limit=1, max_fee_wei='1', status='confirmed')
        FuturosRound.objects.filter(pk=self.row.pk).update(state='returning', home_tx=tx, relay_home={
            'request_id': '0x' + 'bb' * 32, 'amount': 19_000_000, 'attempt': 1, 'tx_hash': tx.signed_tx_hash})
        self.relay = 'refund'
        self.chain = state(evm_usdc6=19_000_000, traded=True, closing=True)
        self.step()
        self.row.refresh_from_db()
        self.assertIsNone(self.row.home_tx_id)
        self.assertEqual(self.row.relay_home['tx_hash'], '')
        home = {'v2': {'orderId': '0x' + 'aa' * 32, 'orderSignature': '0x' + '00' * 65,
                       'orderData': json.loads((FIXTURES / 'return_hyperevm_to_bsc.json').read_text())['orderData']},
                'request_id': '0x' + 'cc' * 32}
        with mock.patch('futuros_agent.relay.quote_home', return_value=home):
            self.step()
        self.row.refresh_from_db()
        self.assertEqual((self.row.relay_home['attempt'], self.row.relay_home['request_id']), (2, '0x' + 'cc' * 32))

    def test_never_empty_after_a_send_home(self):
        FuturosRound.objects.filter(pk=self.row.pk).update(state='flat', relay_home={'tx_hash': '0x' + '1' * 64})
        self.chain = state(traded=True)
        self.assertEqual(self.step(), 'attention')

    def test_the_owners_close_sends_the_whole_position_in_corewriters_units(self):
        FuturosRound.objects.filter(pk=self.row.pk).update(state='open')
        self.row.refresh_from_db()
        self.chain = state(account_value_usd6=19_000_000, position_szi=18, ntl_pos_usd6=10_000_000, traded=True)
        typed = flow.owner_action_typed(self.account, self.row, 'close')
        # 0.00018 BTC: szi 18 in szDecimals (5) units is 18_000 in CoreWriter's 1e8.
        self.assertEqual(typed['message']['sz'], 18 * 10 ** 3)
        self.assertEqual(typed['primaryType'], 'Close')

    def test_untraded_money_without_a_signed_sweep_needs_attention_and_ops_hear(self):
        from config import ops_alerts
        FuturosRound.objects.filter(pk=self.row.pk).update(state='flat')
        self.unsigned_sweep_ok = False
        self.chain = state(account_value_usd6=19_500_000, withdrawable_usd6=19_500_000, spot_hype_wei8=1, traded=True)
        self.assertEqual(self.step(), 'attention')
        self.assertTrue(ops_alerts.send_ops_alert.called)
        self.assertEqual(FuturosRound.objects.get(pk=self.row.pk).error_code, 'sweep_needs_signature')

    def test_revoking_the_key_stops_a_pull_not_yet_sent(self):
        from agent_api import keys
        keys.revoke(self.user, None)
        self.row.refresh_from_db()
        self.assertEqual((self.row.state, self.row.error_code), ('failed', 'key_revoked'))

    def test_a_reverted_core_gas_is_sent_again(self):
        FuturosRound.objects.filter(pk=self.row.pk).update(state='flat')
        self.chain = state(account_value_usd6=19_500_000, withdrawable_usd6=19_500_000, traded=True, closing=True)
        self.step()
        self.tx_status = 'reverted'
        self.step()
        kinds = [s[1] for s in self.sent if s[0] == 'futuros_core_gas']
        self.assertEqual(kinds, [f'{self.row.internal_id}:0', f'{self.row.internal_id}:1'])

    def test_a_signature_the_contract_refuses_is_refused_here(self):
        message = open_message()
        sig = sign(BOT, 'Open', HYPER, message)
        raw = bytes.fromhex(sig[2:])
        low_v = '0x' + (raw[:64] + bytes([raw[64] - 27])).hex()  # v 0/1
        n = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
        high_s = '0x' + (raw[:32] + (n - int.from_bytes(raw[32:64], 'big')).to_bytes(32, 'big')
                         + bytes([55 - raw[64]])).hex()
        for bad in (low_v, high_s):
            self.assertIsNone(abi.recover('Open', HYPER, message, bad))
        self.assertEqual(abi.recover('Open', HYPER, message, sig), BOT.address.lower())


class SimulationValueTests(TestCase):
    @override_settings(HYPEREVM_RELAYER_KMS_KEY_ALIAS='a', HYPER_ACCOUNT_FACTORY_ADDRESS=FACTORY)
    def test_the_simulation_carries_the_value(self):
        from futuros_agent import hyperevm
        seen = {}

        def eth_call(to, data, sender=None, gas=None, value=0):
            seen['value'] = value
            raise RuntimeError('execution reverted')
        with mock.patch('futuros_agent.hyperevm.signer', return_value=SimpleNamespace(address='0x' + '01' * 20)), \
                mock.patch('futuros_agent.hyperevm.eth_call', side_effect=eth_call):
            with self.assertRaises(hyperevm.HyperEvmError):
                hyperevm.send('futuros_core_gas', 'x', HYPER, abi.fund_core_gas_call(), gas=100_000, value=10 ** 16)
        self.assertEqual(seen['value'], 10 ** 16)


class QuoteRequestIdTests(SimpleTestCase):
    """A quote whose request ID status() could never follow is refused, never stored."""

    def test_a_bad_request_id_is_refused(self):
        from futuros_agent import relay as futuros
        for bad in ({'requestId': None}, {'requestId': '0x12'}, {'requestId': 42}, {}):
            client = mock.Mock()
            client._request.return_value = dict(bad, protocol={'v2': {}})
            with mock.patch('payment_accounts.relay.ops_alert') as alert, \
                 self.assertRaises(futuros.QuoteRefused) as refused:
                futuros._quote(999, 56, '0x' + '11' * 20, '0x' + '22' * 20, 1, '0x' + '33' * 20,
                               '0x' + '44' * 20, '0x' + '33' * 20, client=client)
            self.assertEqual(refused.exception.code, 'relay_quote_shape')
            self.assertEqual(alert.call_args.args[1], 'shape_futuros')

    def test_an_answer_without_its_signed_order_alerts(self):
        from futuros_agent import relay as futuros
        for protocol in (None, 'x', ['v2'], {'v2': 'x'}):
            client = mock.Mock()
            client._request.return_value = {'requestId': '0x' + 'ab' * 32, 'protocol': protocol}
            with mock.patch('payment_accounts.relay.ops_alert') as alert, self.assertRaises(futuros.QuoteRefused):
                futuros._quote(999, 56, '0x' + '11' * 20, '0x' + '22' * 20, 1, '0x' + '33' * 20,
                               '0x' + '44' * 20, '0x' + '33' * 20, client=client)
            self.assertEqual(alert.call_args.args[1], 'protocol_v2_futuros')
