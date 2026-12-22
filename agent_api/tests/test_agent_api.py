"""Agent API keys (register / replace / revoke the bot's public address),
signed requests, the read API and spot orders."""
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from eth_account import Account as EthAccount
from eth_account.messages import encode_typed_data

from agent_api import keys
from agent_api.models import AgentApiKey, AgentApiKeyEvent, AgentApiRequest

# The bots' own keys (in a real bot, never anywhere near Confío).
BOT = EthAccount.from_key('0x' + '11' * 32)
BOT2 = EthAccount.from_key('0x' + '22' * 32)
OTHER_BOT = EthAccount.from_key('0x' + '33' * 32)
WALLET = '0x' + '44' * 20
CONTRACT = '0x' + 'b2' * 20
ANDROID = {'HTTP_X_CONFIO_PLATFORM': 'android', 'HTTP_X_CONFIO_VERSION': '9.0.0', 'HTTP_X_CONFIO_BUILD': '9999',
           'HTTP_X_CONFIO_FACE_CAPABLE': '1', 'HTTP_USER_AGENT': 'okhttp', 'REMOTE_ADDR': '10.0.0.1'}
IOS = {**ANDROID, 'HTTP_X_CONFIO_PLATFORM': 'ios'}

ALL = '''
query { agentApiKey { hasKey address keyHint canRegister refusalCode refusalMessage docsUrl } }
'''
MUTATION = 'mutation { %s { success error message nextStep address keyHint } }'


def sign(bot, method, path, query='', body=b'', timestamp=None):
    """The Authorization header a bot sends (docs: DOCS['auth'])."""
    import time

    stamp = int(time.time()) if timestamp is None else timestamp
    typed = keys.typed_request(method, path, query, stamp, body)
    signature = bot.sign_message(encode_typed_data(full_message=typed)).signature.hex()
    signature = signature if signature.startswith('0x') else '0x' + signature
    return f'Confio-Agent address={bot.address},timestamp={stamp},signature={signature}'


BOTS = {bot.address.lower(): bot for bot in (BOT, BOT2, OTHER_BOT)}


def proof(bot, owner, signed_at=None):
    """(signature, signedAt) of RegisterAgentKey: the bot proves it holds its key, for `owner`'s wallet."""
    import time

    stamp = int(time.time()) if signed_at is None else signed_at
    typed = keys.registration_typed(owner.lower(), stamp)
    signature = bot.sign_message(encode_typed_data(full_message=typed)).signature.hex()
    return (signature if signature.startswith('0x') else '0x' + signature), str(stamp)


@override_settings(FACE_STEP_UP_ENABLED=True, AGENT_API_RATE_LIMIT_PER_MINUTE=60)
class Base(TestCase):
    def setUp(self):
        from users.models import Account

        cache.clear()
        # One fixed minute for every per-minute counter: no flake at a boundary.
        import time as real_time
        for target, value in (('agent_api.keys._minute', mock.Mock(return_value=29_000_000)),
                              ('agent_api.keys._day', mock.Mock(return_value=20_000)),
                              ('agent_api.views.time', SimpleNamespace(time=lambda: 29_000_000 * 60.0 + 1,
                                                                       monotonic=real_time.monotonic))):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.user = self.make_user('bot_owner')
        self.personal = Account.objects.get(user=self.user, account_type='personal', account_index=0)
        self.smart = self.subscribe(self.user)
        self.verify(self.user)

    def make_user(self, name, wallet=WALLET):
        from users.models import Account

        user = get_user_model().objects.create_user(username=name, password='x', firebase_uid=f'uid-{name}')
        Account.objects.create(user=user, account_type='personal', account_index=0, bsc_address=wallet)
        return user

    def subscribe(self, user, contract=CONTRACT, paid_days=30, status='active'):
        from smart_account.models import SmartAccount
        from users.models import Account

        personal = Account.objects.get(user=user, account_type='personal', account_index=0)
        row = Account.objects.create(user=user, account_type='smart', account_index=0, bsc_address=contract)
        return SmartAccount.objects.create(owner_user=user, owner_account=personal, account=row,
                                           contract_address=contract, status=status, plan='annual',
                                           paid_until=timezone.now() + timedelta(days=paid_days))

    def verify(self, user):
        from security.models import FaceReference, IdentityVerification

        identity = IdentityVerification.objects.create(
            user=user, status='verified', verified_first_name='Bot', verified_last_name='Owner',
            verified_date_of_birth='1990-01-01', verified_nationality='ARG', verified_country='ARG',
            verified_at=timezone.now(), document_type='national_id', document_number=f'ID{user.pk}',
            document_issuing_country='ARG', risk_factors={'provider': 'didit', 'account_type': 'personal'})
        # The reference selfie Face compares against (startFaceCheck needs it).
        FaceReference.objects.create(user=user, identity_verification=identity, s3_key='k', sha256='0' * 64,
                                     source='test')

    def face(self, user=None, purpose='agent_api_key'):
        from security.models import FaceCheck

        n = FaceCheck.objects.count()
        return FaceCheck.objects.create(user=user or self.user, purpose=purpose,
                                        liveness_session_id=f'session-{n}', status='passed', challenge='full',
                                        completed_at=timezone.now())

    def gql(self, query, user=None, meta=ANDROID, account_type='personal', business_id=None, middleware=None):
        from graphql_jwt.utils import jwt_encode

        from config.schema import schema
        from security.face_client import supports_face, request_headers
        from security.face_context import face_client_supported

        user = user or self.user
        payload = {'type': 'access', 'user_id': user.pk, 'username': user.username, 'auth_token_version': user.auth_token_version,
                   'account_type': account_type, 'account_index': 0, 'business_id': business_id,
                   'exp': int(timezone.now().timestamp()) + 3600, 'origIat': int(timezone.now().timestamp())}
        context = SimpleNamespace(user=user, META={'HTTP_AUTHORIZATION': 'JWT ' + jwt_encode(payload), **meta})
        token = face_client_supported.set(supports_face(request_headers(context)))
        try:
            result = schema.execute(query, context_value=context, middleware=middleware)
        finally:
            face_client_supported.reset(token)
        self.assertIsNone(result.errors, result.errors)
        return result.data

    def wallet_of(self, user):
        from users.models import Account
        return Account.objects.get(user=user, account_type='personal', account_index=0).bsc_address

    def mutate(self, name, session='latest', address=None, signature=None, signed_at=None, **kw):
        """`session`: 'latest' = the newest unspent check of the caller (what
        the app passes after completeFaceCheck). `address`: the bot's (BOT's
        for a register, BOT2's for a replace, by default)."""
        from security.models import FaceCheck

        call = name
        if name != 'revokeAgentApiKey':
            if session == 'latest':
                check = (FaceCheck.objects.filter(user=kw.get('user') or self.user, consumed_at__isnull=True)
                         .order_by('-pk').first())
                session = check.liveness_session_id if check else 'none'
            if address is None:
                address = BOT.address if name == 'registerAgentApiKey' else BOT2.address
            if signature is None:
                bot = BOTS.get(str(address).lower(), BOT)
                signature, made_at = proof(bot, self.wallet_of(kw.get('user') or self.user))
                signed_at = made_at if signed_at is None else signed_at
            call = (f'{name}(address: "{address}", signature: "{signature}", signedAt: "{signed_at}", '
                    f'faceSessionId: "{session}")')
        return self.gql(MUTATION % call, **kw)[name]

    def signed_in(self, bot, user=None):
        """The key a bot's signed request authenticates as (raises ApiAuthError)."""
        path = '/agent/v1/account'
        cache.clear()  # each check is a new request, never a replay of the last one
        return keys.authenticate(keys.parse_authorization(sign(bot, 'GET', path)), method='GET', path=path,
                                 query='', body=b'')

    def register(self, user, bot):
        check = self.face(user)
        signature, signed_at = proof(bot, self.wallet_of(user))
        return keys.register(user, keys.ClientInfo('10.0.0.1', 'okhttp', 'android', '9', True), bot.address,
                             signature, signed_at, check.liveness_session_id)


class KeyLifecycleTests(Base):
    def test_register_needs_face_and_stores_only_the_address(self):
        out = self.mutate('registerAgentApiKey')
        self.assertFalse(out['success'])
        self.assertEqual((out['error'], out['nextStep']), ('face_required', 'face_check'))
        self.assertFalse(AgentApiKey.objects.exists())

        self.face()
        out = self.mutate('registerAgentApiKey')
        self.assertTrue(out['success'], out)
        key = AgentApiKey.objects.get()
        self.assertEqual((out['address'], key.address), (BOT.address.lower(), BOT.address.lower()))
        self.assertEqual(out['keyHint'], key.hint)
        self.assertTrue(key.hint.startswith('0x') and '…' in key.hint)
        # Nothing that can sign is stored anywhere on the row.
        self.assertEqual({f.name for f in AgentApiKey._meta.fields} & {'secret_hmac', 'sealed_token', 'prefix'},
                         set())
        event = AgentApiKeyEvent.objects.get(action='issued')
        self.assertEqual((event.action, event.platform, event.ip), ('issued', 'android', '10.0.0.1'))
        self.assertTrue(event.face_action_key.startswith('key:'))
        self.assertEqual(len(event.face_action_key), 68)
        self.assertEqual(self.signed_in(BOT), key)

        self.face()
        self.assertEqual(self.mutate('registerAgentApiKey', address=BOT2.address)['error'], 'key_exists')

    def test_bad_addresses_are_refused_before_face(self):
        from security.models import FaceCheck

        check = self.face()
        bad_checksum = BOT.address[:-1] + ('A' if BOT.address[-1] != 'A' else 'B')
        for address, code in (('nope', 'bad_address'), ('0x' + '0' * 40, 'bad_address'),
                              ('0x' + '1' * 39, 'bad_address'), (bad_checksum, 'bad_address'),
                              (WALLET, 'own_wallet_address'), (CONTRACT, 'own_wallet_address'),
                              (CONTRACT.upper().replace('0X', '0x'), 'own_wallet_address')):
            self.assertEqual(self.mutate('registerAgentApiKey', address=address)['error'], code, address)
        check.refresh_from_db()
        self.assertIsNone(check.consumed_at)
        # Lowercase and all-caps carry no checksum: accepted as typed.
        self.assertTrue(self.mutate('registerAgentApiKey', address=BOT.address.lower())['success'])
        self.assertEqual(FaceCheck.objects.filter(consumed_at__isnull=False).count(), 1)

    def test_only_the_holder_of_the_key_can_register_its_address(self):
        import time

        from security.models import FaceCheck

        check = self.face()
        # The bot's address is public; its proof is not: someone else's signature, or one the bot made for
        # another person's wallet, registers nothing, and no Face check is spent on it.
        wrong = (proof(OTHER_BOT, WALLET), proof(BOT, '0x' + '5f' * 20), proof(BOT, WALLET, int(time.time()) - 700),
                 proof(BOT, WALLET, int(time.time()) + 700), ('0x' + '1b' * 65, str(int(time.time()))),
                 ('nope', '1'), (proof(BOT, WALLET)[0], 'soon'))
        for signature, signed_at in wrong:
            out = self.mutate('registerAgentApiKey', signature=signature, signed_at=signed_at)
            self.assertEqual(out['error'], 'bad_registration', (signature[:12], signed_at))
        check.refresh_from_db()
        self.assertIsNone(check.consumed_at)
        self.assertTrue(self.mutate('registerAgentApiKey')['success'])
        self.assertEqual(FaceCheck.objects.filter(consumed_at__isnull=False).count(), 1)
        # Replacing needs the new bot's own proof too.
        self.face()
        self.assertEqual(self.mutate('replaceAgentApiKey', signature=proof(BOT, WALLET)[0])['error'],
                         'bad_registration')

    @override_settings(BSC_CHAIN_ID=97)
    def test_a_testnet_signature_is_no_mainnet_signature(self):
        self.face()
        signature, signed_at = proof(BOT, WALLET)  # signed for chain 97
        with override_settings(BSC_CHAIN_ID=56):
            out = self.mutate('registerAgentApiKey', signature=signature, signed_at=signed_at)
        self.assertEqual(out['error'], 'bad_registration')
        self.assertTrue(self.mutate('registerAgentApiKey')['success'])
        header = sign(BOT, 'GET', '/agent/v1/account')
        path = '/agent/v1/account'
        with override_settings(BSC_CHAIN_ID=56), self.assertRaises(keys.ApiAuthError):
            keys.authenticate(keys.parse_authorization(header), method='GET', path=path, query='', body=b'')

    def test_an_address_is_one_persons_key(self):
        other = self.make_user('other_reg', wallet='0x' + '5c' * 20)
        self.verify(other)
        self.subscribe(other, contract='0x' + 'c7' * 20)
        self.register(other, BOT)
        self.face()
        self.assertEqual(self.mutate('registerAgentApiKey')['error'], 'address_in_use')
        self.face()
        self.assertTrue(self.mutate('registerAgentApiKey', address=BOT2.address)['success'])
        self.face()
        self.assertEqual(self.mutate('replaceAgentApiKey', address=BOT.address)['error'], 'address_in_use')
        # Once revoked there, it may be registered here.
        keys.revoke(other, None)
        self.face()
        self.assertTrue(self.mutate('replaceAgentApiKey', address=BOT.address)['success'])

    def test_status_shows_the_address(self):
        self.face()
        self.mutate('registerAgentApiKey')
        status = self.gql(ALL)['agentApiKey']
        self.assertEqual((status['hasKey'], status['address'], status['canRegister']),
                         (True, BOT.address.lower(), True))
        self.assertIsNone(status['refusalCode'])

    def test_key_and_withdrawal_face_checks_never_stand_in_for_each_other(self):
        from security.face_step_up import require_face_step_up, withdrawal_action_key

        self.face(purpose='withdrawal')
        # A check given for a send does not register a key…
        self.assertEqual(self.mutate('registerAgentApiKey')['error'], 'face_required')
        self.face()
        self.assertTrue(self.mutate('registerAgentApiKey')['success'])
        # …and a check given for a key never approves a send.
        self.face()
        send = withdrawal_action_key('send', 1, {'amount': '500'})
        with mock.patch('security.face_step_up.step_up_applies', return_value=True):
            from security.models import FaceCheck
            FaceCheck.objects.filter(purpose='withdrawal').update(consumed_at=timezone.now(), consumed_by='x')
            self.assertNotEqual(require_face_step_up(self.user, 'withdrawal', action_key=send, consume=True), '')

    def test_refusals_are_recorded(self):
        self.mutate('registerAgentApiKey')
        self.mutate('registerAgentApiKey', meta=IOS)
        events = list(AgentApiKeyEvent.objects.order_by('pk').values_list('action', 'operation', 'code', 'key'))
        self.assertEqual(events, [('refused', 'register', 'face_required', None),
                                  ('refused', 'register', 'android_only', None)])
        for _ in range(5):
            self.mutate('registerAgentApiKey', meta=IOS)
        # One per person, operation and reason per minute.
        self.assertEqual(AgentApiKeyEvent.objects.count(), 2)

    def test_refusals_stay_bounded_with_the_cache_down(self):
        with mock.patch('django.core.cache.cache.add', side_effect=RuntimeError('redis down')), \
                mock.patch('agent_api.keys.NO_CACHE_REFUSALS_PER_MINUTE', 3), \
                mock.patch.dict('agent_api.keys._NO_CACHE_REFUSALS', {'minute': None, 'count': 0}):
            for _ in range(10):
                keys.record_refusal(self.user, 'register', 'no_key', None)
        self.assertEqual(AgentApiKeyEvent.objects.filter(action='refused').count(), 3)

    def test_refusal_rows_are_capped_per_day(self):
        with mock.patch('agent_api.keys.REFUSALS_PER_DAY', 2):
            for code in ('a', 'b', 'c', 'd'):
                keys.record_refusal(self.user, 'register', code, None)
        self.assertEqual(AgentApiKeyEvent.objects.filter(action='refused').count(), 2)

    def test_the_docs_url_is_always_https(self):
        from agent_api.schema import _docs_url

        request = SimpleNamespace(get_host=lambda: 'confio.lat')
        with override_settings(API_HOST='api.confio.lat'):
            self.assertEqual(_docs_url(request), 'https://api.confio.lat/agent/v1/')  # whichever host the app asked
        testnet = SimpleNamespace(get_host=lambda: 'testnet.confio.lat')
        with override_settings(API_HOST=''):  # off mainnet: the app's own host, never prod's
            self.assertEqual(_docs_url(testnet), 'https://testnet.confio.lat/agent/v1/')

    def test_deleting_the_account_revokes_its_key(self):
        self.face()
        self.mutate('registerAgentApiKey')
        self.user.soft_delete()
        key = AgentApiKey.objects.get()
        self.assertEqual(key.revoked_reason, 'deleted')
        self.user.deleted_at = None
        self.user.is_active = True
        self.user.save()
        with self.assertRaises(keys.ApiAuthError):
            self.signed_in(BOT)

    def test_admin_cannot_filter_on_free_columns(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiKeyAdmin

        admin = AgentApiKeyAdmin(AgentApiKey, AdminSite())
        request = RequestFactory().get('/')
        for lookup in ('address__startswith', 'address__regex', 'last_used_ip'):
            self.assertFalse(admin.lookup_allowed(lookup, 'g', request))
        self.assertTrue(admin.lookup_allowed('revoked_reason', 'admin', request))
        from agent_api.admin import AgentApiKeyEventAdmin, AgentApiOrderAdmin, AgentApiRequestAdmin
        from agent_api.models import AgentApiOrder
        for cls, model in ((AgentApiRequestAdmin, AgentApiRequest), (AgentApiKeyEventAdmin, AgentApiKeyEvent),
                           (AgentApiOrderAdmin, AgentApiOrder)):
            for lookup in ('user_agent__icontains', 'query__regex', 'path__regex', 'ip', 'client_order_id'):
                self.assertFalse(cls(model, AdminSite()).lookup_allowed(lookup, 'x', request), lookup)
            self.assertTrue(cls(model, AdminSite()).lookup_allowed('user__id__exact', '1', request))

    def test_replace_kills_the_old_key_at_once(self):
        self.face()
        self.mutate('registerAgentApiKey')
        self.assertEqual(self.mutate('replaceAgentApiKey')['error'], 'face_required')
        self.face()
        self.assertEqual(self.mutate('replaceAgentApiKey', address=BOT.address)['error'], 'same_address')
        out = self.mutate('replaceAgentApiKey')
        self.assertTrue(out['success'], out)
        with self.assertRaises(keys.ApiAuthError):
            self.signed_in(BOT)
        self.assertEqual(self.signed_in(BOT2).user, self.user)
        dead = AgentApiKey.objects.get(revoked_at__isnull=False)
        self.assertEqual((dead.revoked_reason, dead.address), ('rotated', BOT.address.lower()))
        self.assertEqual(AgentApiKey.objects.get(revoked_at__isnull=True).replaces, dead)

    def test_revoke_asks_nothing_and_works_from_ios(self):
        self.face()
        self.mutate('registerAgentApiKey')
        out = self.mutate('revokeAgentApiKey', meta=IOS)
        self.assertTrue(out['success'])
        with self.assertRaises(keys.ApiAuthError):
            self.signed_in(BOT)
        self.assertEqual(self.mutate('revokeAgentApiKey')['error'], 'no_key')
        # A new key after a revoke needs its own Face check.
        self.assertEqual(self.mutate('registerAgentApiKey')['error'], 'face_required')

    def test_ios_and_unknown_clients_are_refused(self):
        self.face()
        for meta, code in ((IOS, 'android_only'), ({}, 'android_only'),
                           ({**ANDROID, 'HTTP_X_CONFIO_FACE_CAPABLE': '0'}, 'update_required')):
            out = self.mutate('registerAgentApiKey', meta=meta)
            self.assertEqual(out['error'], code)
            self.assertEqual(self.gql(ALL, meta=meta)['agentApiKey']['refusalCode'], code)
        self.assertFalse(AgentApiKey.objects.exists())

    def test_subscription_and_kyc_required(self):
        stranger = self.make_user('no_sub', wallet='0x' + '55' * 20)
        self.verify(stranger)
        self.face(stranger)
        self.assertEqual(self.mutate('registerAgentApiKey', user=stranger)['error'], 'subscription_required')
        unverified = self.make_user('no_kyc', wallet='0x' + '56' * 20)
        self.subscribe(unverified, contract='0x' + 'c3' * 20)
        self.assertEqual(self.mutate('registerAgentApiKey', user=unverified)['error'], 'kyc_required')
        lapsed = self.make_user('lapsed', wallet='0x' + '57' * 20)
        self.verify(lapsed)
        self.subscribe(lapsed, contract='0x' + 'c4' * 20, paid_days=-1)
        self.assertEqual(self.mutate('registerAgentApiKey', user=lapsed)['error'], 'subscription_required')

    def test_face_that_cannot_apply_refuses(self):
        self.face()
        with mock.patch('security.face_step_up.step_up_applies', return_value=False):
            self.assertEqual(self.mutate('registerAgentApiKey')['error'], 'face_unavailable')

    def test_a_light_face_check_is_not_enough(self):
        from security.models import FaceCheck

        FaceCheck.objects.create(user=self.user, purpose='agent_api_key', liveness_session_id='light-1',
                                 status='passed', challenge='light', completed_at=timezone.now())
        self.assertEqual(self.mutate('registerAgentApiKey')['error'], 'face_required')

    def test_an_identity_review_hold_does_not_gate_keys(self):
        # It guards money leaving the account and needs staff to clear.
        # Through the project's real GraphQL middleware stack.
        from django.conf import settings
        from django.utils.module_loading import import_string

        from security.models import FaceCheck

        middleware = [import_string(path)() for path in settings.GRAPHENE['MIDDLEWARE']]
        self.face()
        session = FaceCheck.objects.filter(consumed_at__isnull=True).latest('pk').liveness_session_id
        with mock.patch('security.identity_reuse.outgoing_identity_restriction',
                        return_value='Restringida.') as hold:
            signature, signed_at = proof(BOT, WALLET)
            out = self.gql(MUTATION % (f'registerAgentApiKey(address: "{BOT.address}", signature: "{signature}", '
                                       f'signedAt: "{signed_at}", faceSessionId: "{session}")'),
                           middleware=middleware)['registerAgentApiKey']
        self.assertTrue(out['success'], out)
        self.assertTrue(hold.called, 'the hold must have been asked, and not gate the key')

    def test_a_failure_after_face_gives_the_check_back(self):
        from security.models import FaceCheck

        check = self.face()
        with mock.patch('agent_api.keys._event', side_effect=RuntimeError('db')):
            self.assertEqual(self.mutate('registerAgentApiKey')['error'], 'unavailable')
        check.refresh_from_db()
        self.assertIsNone(check.consumed_at)
        self.assertFalse(AgentApiKey.objects.exists())
        self.assertTrue(self.mutate('registerAgentApiKey')['success'])
        check = self.face()
        with mock.patch('agent_api.keys._event', side_effect=RuntimeError('db')):
            self.assertEqual(self.mutate('replaceAgentApiKey')['error'], 'unavailable')
        check.refresh_from_db()
        self.assertIsNone(check.consumed_at)
        FaceCheck.objects.filter(pk=check.pk).delete()
        self.assertEqual(list(AgentApiKey.objects.filter(revoked_at__isnull=True).values_list('address', flat=True)),
                         [BOT.address.lower()])

    def test_a_register_that_loses_the_race_gives_the_check_back(self):
        # The other register committed first; this one passed the early check
        # (live_key saw nothing) and meets the real unique constraint.
        AgentApiKey.objects.create(user=self.user, address='0x' + 'f' * 40)
        check = self.face()
        with mock.patch('agent_api.keys.live_key', return_value=None):
            self.assertEqual(self.mutate('registerAgentApiKey')['error'], 'key_exists')
        check.refresh_from_db()
        self.assertIsNone(check.consumed_at)
        # The transaction is still usable after the constraint error.
        self.assertEqual(AgentApiKey.objects.count(), 1)

    def test_status_never_promises_a_register_the_gate_refuses(self):
        self.assertTrue(self.gql(ALL)['agentApiKey']['canRegister'])
        self.smart.paid_until = timezone.now() - timedelta(minutes=1)
        self.smart.save()
        status = self.gql(ALL)['agentApiKey']
        self.assertEqual((status['canRegister'], status['refusalCode']), (False, 'subscription_required'))
        self.assertFalse(self.gql(ALL, meta=IOS)['agentApiKey']['canRegister'])

    def test_holder_checks_run_again_under_the_lock(self):
        from security.models import UserBan

        real_gate = keys._gate

        def gate_then_ban(user, client):
            real_gate(user, client)
            UserBan.objects.create(user=user, ban_type='permanent', reason='fraud', reason_details='x')

        check = self.face()
        with mock.patch('agent_api.keys._gate', side_effect=gate_then_ban):
            self.assertEqual(self.mutate('registerAgentApiKey', session=check.liveness_session_id)['error'],
                             'account_restricted')
        self.assertFalse(AgentApiKey.objects.exists())

    def test_a_just_deleted_user_is_still_locked(self):
        self.user.soft_delete()
        self.assertEqual(keys._lock_user(self.user.pk).pk, self.user.pk)

    def test_status_never_breaks_the_perfil_query(self):
        with mock.patch('agent_api.keys.live_key', side_effect=RuntimeError('db')):
            status = self.gql(ALL)['agentApiKey']
        self.assertEqual((status['refusalCode'], status['canRegister']), ('unavailable', False))
        with mock.patch('smart_account.context.personal_account', side_effect=RuntimeError('db')):
            status = self.gql(ALL)['agentApiKey']
        self.assertEqual(status['refusalCode'], 'unavailable')

    def test_status_says_when_there_is_no_reference_selfie(self):
        from security.face_step_up import NO_REFERENCE_MESSAGE

        with mock.patch('security.face_step_up._active_reference', return_value=None):
            status = self.gql(ALL)['agentApiKey']
        self.assertEqual((status['canRegister'], status['refusalMessage']), (False, NO_REFERENCE_MESSAGE))

    def test_a_failed_refusal_write_does_not_use_the_day_cap(self):
        with mock.patch('agent_api.keys.REFUSALS_PER_DAY', 1), \
                mock.patch('agent_api.keys._event', side_effect=RuntimeError('db')):
            keys.record_refusal(self.user, 'register', 'a', None)
        keys.record_refusal(self.user, 'register', 'b', None)
        self.assertEqual(AgentApiKeyEvent.objects.filter(action='refused').count(), 1)

    def test_a_revoke_of_a_key_since_replaced_leaves_the_new_one(self):
        self.face()
        self.mutate('registerAgentApiKey')
        old = AgentApiKey.objects.get()
        self.face()
        self.mutate('replaceAgentApiKey')
        # The admin's stale row: its key_id is no longer the live one.
        self.assertIsNone(keys.revoke(self.user, None, reason='admin', key_id=old.pk))
        self.assertEqual(self.signed_in(BOT2).user, self.user)

    def test_admin_lists_only_live_keys(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiKeyAdmin

        self.face()
        self.mutate('registerAgentApiKey')
        self.face()
        self.mutate('replaceAgentApiKey')
        boss = get_user_model().objects.create_superuser(username='boss7', password='x', firebase_uid='boss7')
        request = RequestFactory().get('/', {'state': 'live'})
        request.user = boss
        live = AgentApiKeyAdmin(AgentApiKey, AdminSite()).get_changelist_instance(request).get_queryset(request)
        self.assertEqual([k.revoked_at for k in live], [None])

    def test_a_raw_fixture_load_has_no_side_effects(self):
        from agent_api.signals import revoke_on_account_deletion

        with mock.patch('agent_api.keys.revoke') as revoke:
            revoke_on_account_deletion(None, SimpleNamespace(pk=1, deleted_at=timezone.now()), raw=True)
        revoke.assert_not_called()

    def test_status_tells_before_face_what_face_would_refuse(self):
        with mock.patch('security.face_step_up.step_up_applies', return_value=False):
            self.assertEqual(self.gql(ALL)['agentApiKey']['refusalCode'], 'face_unavailable')
        self.assertTrue(self.gql(ALL)['agentApiKey']['canRegister'])

    def test_only_the_check_the_request_names_is_spent(self):
        from security.models import FaceCheck

        owners = self.face()
        # A stolen session racing the owner's own Face: it does not know the
        # sessionId, so it cannot spend that check.
        for session in ('', 'guess', 'session-999'):
            self.assertEqual(self.mutate('registerAgentApiKey', session=session)['error'], 'face_required')
        other = self.make_user('someone', wallet='0x' + '59' * 20)
        theirs = self.face(other)
        self.assertEqual(self.mutate('registerAgentApiKey', session=theirs.liveness_session_id)['error'],
                         'face_required')
        owners.refresh_from_db()
        self.assertIsNone(owners.consumed_at)
        out = self.mutate('registerAgentApiKey', session=owners.liveness_session_id)
        self.assertTrue(out['success'])
        owners.refresh_from_db()
        self.assertTrue(owners.consumed_by.startswith('key:'))
        # Spent: naming it again does not replace the key.
        self.assertEqual(self.mutate('replaceAgentApiKey', session=owners.liveness_session_id)['error'],
                         'face_required')
        self.assertEqual(FaceCheck.objects.filter(user=other, consumed_at__isnull=False).count(), 0)

    def test_refusals_from_another_context_are_recorded(self):
        from users.models import Account, Business

        business = Business.objects.create(name='Otra')
        Account.objects.create(user=self.user, account_type='business', account_index=0, business=business,
                               bsc_address='0x' + '67' * 20)
        self.mutate('registerAgentApiKey', account_type='business', business_id=business.id)
        self.mutate('revokeAgentApiKey')
        events = set(AgentApiKeyEvent.objects.values_list('operation', 'code'))
        self.assertEqual(events, {('register', 'personal_only'), ('revoke', 'no_key')})

    def test_the_smart_context_gate_stops_the_mutations_first(self):
        from graphql_jwt.utils import jwt_encode

        from config.schema import schema
        from smart_account.context import REFUSAL_CODE, SmartContextGateMiddleware

        self.face()
        payload = {'type': 'access', 'user_id': self.user.pk, 'username': self.user.username,
                   'auth_token_version': self.user.auth_token_version, 'account_type': 'smart',
                   'account_index': 0, 'business_id': None,
                   'exp': int(timezone.now().timestamp()) + 3600, 'origIat': int(timezone.now().timestamp())}
        context = SimpleNamespace(user=self.user, META={'HTTP_AUTHORIZATION': 'JWT ' + jwt_encode(payload), **ANDROID})
        for name in (f'registerAgentApiKey(address: "{BOT.address}", signature: "0x", signedAt: "1", '
                     'faceSessionId: "x")', 'revokeAgentApiKey'):
            result = schema.execute(MUTATION % name, context_value=context,
                                    middleware=[SmartContextGateMiddleware()])
            self.assertEqual(result.errors[0].extensions['code'], REFUSAL_CODE)
        self.assertFalse(AgentApiKey.objects.exists())

    def test_only_the_personal_context(self):
        from users.models import Account, Business

        self.face()
        self.assertEqual(self.mutate('registerAgentApiKey', account_type='smart')['error'], 'personal_only')
        business = Business.objects.create(name='Tienda')
        Account.objects.create(user=self.user, account_type='business', account_index=0, business=business,
                               bsc_address='0x' + '66' * 20)
        # Even the business's own owner.
        out = self.mutate('registerAgentApiKey', account_type='business', business_id=business.id)
        self.assertEqual(out['error'], 'personal_only')
        self.assertIsNone(self.gql(ALL, account_type='business', business_id=business.id)['agentApiKey'])
        self.assertFalse(AgentApiKey.objects.exists())

    def test_smart_context_gate_refuses_the_mutations(self):
        from smart_account.context import ALLOWED_MUTATIONS

        for name in ('registerAgentApiKey', 'replaceAgentApiKey', 'revokeAgentApiKey'):
            self.assertNotIn(name, ALLOWED_MUTATIONS)

    def test_admin_revoke_is_superuser_only_and_names_the_actor(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiKeyAdmin

        self.face()
        self.mutate('registerAgentApiKey')
        admin = AgentApiKeyAdmin(AgentApiKey, AdminSite())
        staff = get_user_model().objects.create_user(username='ops', password='x', firebase_uid='ops',
                                                     is_staff=True)
        request = RequestFactory().get('/')
        request.user = staff
        self.assertNotIn('revoke_selected', admin.get_actions(request))
        boss = get_user_model().objects.create_superuser(username='boss', password='x', firebase_uid='boss')
        request.user = boss
        self.assertIn('revoke_selected', admin.get_actions(request))
        # A replacement that landed after the page loaded: the new key stays.
        selected = AgentApiKey.objects.filter(pk=AgentApiKey.objects.get().pk)
        list(selected)
        self.face()
        self.mutate('replaceAgentApiKey')
        with mock.patch.object(admin, 'message_user') as told:
            admin.revoke_selected(request, AgentApiKey.objects.filter(pk__in=[k.pk for k in selected]))
        self.assertIn('0 key(s)', told.call_args.args[1])
        self.assertEqual(self.signed_in(BOT2).user, self.user)
        # Now the live one is selected and revoked.
        with mock.patch.object(admin, 'message_user'):
            admin.revoke_selected(request, AgentApiKey.objects.filter(revoked_at__isnull=True))
        with self.assertRaises(keys.ApiAuthError):
            self.signed_in(BOT2)
        event = AgentApiKeyEvent.objects.get(action='revoked')
        self.assertEqual((event.actor, event.user), (boss, self.user))
        self.assertIsNone(event.ip)  # the staff member is the actor, not the owner's device
        self.assertEqual(sorted(AgentApiKey.objects.values_list('revoked_reason', flat=True)), ['admin', 'rotated'])
        # The change form stays read-only even for a superuser.
        self.assertFalse(admin.has_change_permission(request, AgentApiKey.objects.first()))

    def test_one_live_key_per_person_and_per_address_in_the_database(self):
        from django.db import IntegrityError, transaction

        AgentApiKey.objects.create(user=self.user, address='0x' + 'a' * 40)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AgentApiKey.objects.create(user=self.user, address='0x' + 'b' * 40)
        other = self.make_user('db_other', wallet='0x' + '5d' * 20)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AgentApiKey.objects.create(user=other, address='0x' + 'a' * 40)


class ApiCalls(Base):
    """Signed calls through the URLconf (no tests of its own)."""

    def setUp(self):
        super().setUp()
        self.key = self.register(self.user, BOT)
        self.bot = BOT

    def call(self, method, path, token=None, body=None, timestamp=None, **meta):
        """Through the URLconf and the view, without the project middleware
        (its close_old_connections drops a TestCase's connection). `token`:
        None = signed by self.bot, a bot = signed by it, '' = no header, a
        string = that header as it is."""
        from django.test import RequestFactory
        from django.urls import resolve

        url = '/agent/v1/' + path
        route, _, query = url.partition('?')
        raw = b'' if body is None else (body if isinstance(body, bytes) else __import__('json').dumps(body).encode())
        if token == '':
            auth = {}
        elif isinstance(token, str):
            auth = {'HTTP_AUTHORIZATION': token}
        else:
            auth = {'HTTP_AUTHORIZATION': sign(token or self.bot, method.upper(), route, query, raw, timestamp)}
        factory = getattr(RequestFactory(), method)
        if method in ('post', 'put', 'patch'):
            request = factory(url, data=raw, content_type='application/json', **auth, **meta)
        else:
            request = factory(url, **auth, **meta)
        match = resolve(route, urlconf='config.urls_api')
        response = match.func(request, *match.args, **match.kwargs)
        if hasattr(response, 'render'):
            response.render()
        response.json = lambda: __import__('json').loads(response.content)
        return response

    def get(self, path, token=None, **meta):
        return self.call('get', path, token, **meta)

    def post(self, path, body, token=None, **meta):
        return self.call('post', path, token, body=body, **meta)


class ApiTests(ApiCalls):
    def test_bad_signatures_are_401_and_recorded(self):
        import time

        good = sign(BOT, 'GET', '/agent/v1/account')
        forged = good.replace(f'address={BOT.address}', f'address={BOT.address}').rsplit('signature=', 1)[0] + \
            'signature=' + sign(OTHER_BOT, 'GET', '/agent/v1/account').rsplit('signature=', 1)[1]
        cases = ('', 'nope', 'Bearer cfa_x', good.replace('Confio-Agent', 'Other'),
                 sign(OTHER_BOT, 'GET', '/agent/v1/account'),  # a key nobody registered
                 forged,  # BOT's address, another key's signature
                 sign(BOT, 'GET', '/agent/v1/positions'),  # signed for another path
                 sign(BOT, 'POST', '/agent/v1/account'))  # signed for another method
        for header in cases:
            response = self.get('account', token=header)
            self.assertEqual(response.status_code, 401, header)
            self.assertEqual(response.json()['error']['code'], 'invalid_api_key', header)
            self.assertEqual(response['WWW-Authenticate'], 'Confio-Agent')
        # A forgery against a real key is findable, never put on its owner.
        self.assertFalse(AgentApiRequest.objects.filter(key=self.key).exists())
        self.assertFalse(AgentApiRequest.objects.filter(user=self.user).exists())
        self.assertEqual(AgentApiRequest.objects.filter(claimed_address=self.key.address).count(), 1)
        # Too old or too far ahead: its own code, before anything is looked up.
        for stamp in (int(time.time()) - 31, int(time.time()) + 31):
            response = self.get('account', timestamp=stamp)
            self.assertEqual(response.json()['error']['code'], 'stale_timestamp')

    def test_the_same_signed_read_twice_is_fine(self):
        header = sign(BOT, 'GET', '/agent/v1/account')
        with mock.patch('agent_api.products.all_access', return_value={}):
            self.assertEqual(self.get('account', token=header).status_code, 200)
            self.assertEqual(self.get('account', token=header).status_code, 200)

    def test_the_path_and_query_are_signed_as_sent(self):
        # Signed for one form, sent as another: never the same request.
        for signed_path, signed_query, sent in (('/agent/v1/account', '', 'account/'),
                                                ('/agent/v1/account', '', 'account?x=1'),
                                                ('/agent/v1/prices', 'product=stocks&symbols=A',
                                                 'prices?symbols=A&product=stocks'),
                                                ('/agent/v1/account', '', '../v1/account')):
            header = sign(BOT, 'GET', signed_path, signed_query)
            response = self.get(sent, token=header)
            self.assertIn(response.status_code, (401, 404), sent)  # never the signed request's answer

    def test_the_body_is_signed_too(self):
        body = b'{"client_order_id":"a1","product":"stocks","side":"buy","symbol":"TSLA","amount_usd":"5.00"}'
        header = sign(BOT, 'POST', '/agent/v1/orders', '', body)
        response = self.call('post', 'orders', token=header, body=body.replace(b'5.00', b'500.00'))
        self.assertEqual(response.json()['error']['code'], 'invalid_api_key')

    def test_a_revoked_key_is_the_owners_to_see(self):
        keys.revoke(self.user, None)
        self.assertEqual(self.get('account').status_code, 401)
        self.assertEqual(AgentApiRequest.objects.get().key, self.key)

    def test_a_ban_or_a_deleted_account_stops_the_key(self):
        from security.models import UserBan

        ban = UserBan.objects.create(user=self.user, ban_type='permanent', reason='fraud', reason_details='x')
        self.assertEqual(self.get('account').json()['error']['code'], 'account_restricted')
        ban.soft_delete()  # the ban is lifted (deleted_at set)
        self.assertTrue(UserBan.all_objects.filter(pk=ban.pk).exists())
        with mock.patch('agent_api.products.all_access', return_value={}):
            self.assertEqual(self.get('account').status_code, 200)
        get_user_model().objects.filter(pk=self.user.pk).update(deleted_at=timezone.now())
        self.assertEqual(self.get('account').json()['error']['code'], 'account_restricted')

    def test_lapsed_subscription_or_inactive_account_stops_the_key(self):
        self.smart.paid_until = timezone.now() - timedelta(minutes=1)
        self.smart.save()
        response = self.get('account')
        self.assertEqual((response.status_code, response.json()['error']['code']), (403, 'subscription_required'))
        self.smart.paid_until = timezone.now() + timedelta(days=3)
        self.smart.save()
        self.assertEqual(self.get('account').status_code, 200)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.get('account').json()['error']['code'], 'account_restricted')

    def test_account_names_only_the_owner(self):
        with mock.patch('agent_api.products.all_access', return_value={'stocks': {}}) as access:
            data = self.get('account').json()
        self.assertEqual(data['accounts'], {'personal': WALLET, 'smart': CONTRACT})
        self.assertEqual(access.call_args.args[0], self.user)
        record = AgentApiRequest.objects.get(path='/agent/v1/account')
        self.assertEqual((record.user, record.key, record.status_code), (self.user, self.key, 200))

    def test_platform_headers_never_reach_the_checks(self):
        from agent_api.products import ProductAccess

        seen = []

        def crypto(user, meta):
            seen.append(meta)
            return ProductAccess('crypto', True, True, None)

        with mock.patch.dict('agent_api.products._CHECKS', {'crypto': crypto}), \
                mock.patch.dict('agent_api.products.MARKETS', {'crypto': lambda: {'product': 'crypto', 'markets': []}}):
            self.assertEqual(self.get('markets?product=crypto', HTTP_X_CONFIO_PLATFORM='ios').status_code, 200)
        self.assertFalse(any(k.startswith('HTTP_X_CONFIO_') for k in seen[0]))
        # 127.0.0.1 resolves to no country: the address is left out, so no
        # check looks it up again.
        self.assertNotIn('REMOTE_ADDR', seen[0])

    def test_the_ip_country_is_resolved_once_per_call(self):
        from agent_api import products

        with mock.patch('security.geo.get_country_for_ip', return_value='AR') as lookup, \
                mock.patch('security.geo.country_of', return_value='AR'):
            meta = products.api_meta(SimpleNamespace(META={'REMOTE_ADDR': '200.1.1.1', 'HTTP_X_CONFIO_PLATFORM': 'ios'}))
            products.all_access(self.user, meta)
        self.assertEqual(meta['HTTP_CF_IPCOUNTRY'], 'AR')
        self.assertEqual(lookup.call_args_list[0].args, ('200.1.1.1', None))
        self.assertGreater(lookup.call_count, 1)
        # Every later check took the edge-header path (no address lookup).
        for call in lookup.call_args_list[1:]:
            self.assertEqual(call.args[1], 'AR')
        with mock.patch('security.geo.country_for_request', side_effect=RuntimeError('down')):
            kept = products.api_meta(SimpleNamespace(META={'REMOTE_ADDR': '200.1.1.1'}))
        self.assertEqual(kept['REMOTE_ADDR'], '200.1.1.1')

    def test_a_broken_buy_check_keeps_the_market_readable(self):
        from agent_api import products

        def boom():
            raise RuntimeError('fees')

        access = products._decide('stocks', self.user, {}, lambda: True, boom, None)
        self.assertEqual((access.available, access.can_open, access.message),
                         (True, False, products.NO_OPEN_MESSAGES['stocks']))

    @override_settings(PERPS_ENABLED=True, PERPS_IOS_ENABLED=False, PERPS_BLOCKED_COUNTRIES='US,CA,GB,BE')
    def test_the_callers_ip_country_still_refuses_a_product(self):
        with mock.patch('security.geo.country_of', return_value='AR'), \
                mock.patch('security.request_utils.came_through_cloudflare', return_value=True):
            response = self.get('markets?product=futuros', HTTP_CF_IPCOUNTRY='US', HTTP_CF_CONNECTING_IP='8.8.8.8')
        self.assertEqual((response.status_code, response.json()['error']['code']), (403, 'product_not_available'))

    def test_keyless_records_are_capped_per_address_and_in_all(self):
        from agent_api import views

        for _ in range(views.KEYLESS_RECORDS_PER_IP_PER_MINUTE + 5):
            self.get('', token='')
        self.assertEqual(AgentApiRequest.objects.count(), views.KEYLESS_RECORDS_PER_IP_PER_MINUTE)
        with mock.patch('agent_api.views.KEYLESS_RECORDS_PER_MINUTE', 3), \
                mock.patch('agent_api.views.KEYLESS_RECORDS_PER_IP_PER_MINUTE', 100):
            cache.clear()
            before = AgentApiRequest.objects.count()
            for n in range(6):
                self.get('', token='', REMOTE_ADDR=f'10.2.0.{n}')
        self.assertEqual(AgentApiRequest.objects.count() - before, 3)

    def test_ipv4_mapped_addresses_keep_their_own_bucket(self):
        self.assertEqual(keys._ip_bucket('::ffff:10.0.0.1'), '10.0.0.1')
        self.assertNotEqual(keys._ip_bucket('::ffff:10.0.0.1'), keys._ip_bucket('::ffff:10.0.0.2'))

    def test_other_request_errors_keep_their_status(self):
        from django.http import Http404
        from rest_framework.exceptions import ParseError, PermissionDenied

        from agent_api.views import exception_handler

        context = {'request': SimpleNamespace(_request=SimpleNamespace())}
        for exc, status in ((ParseError(), 400), (PermissionDenied(), 403), (Http404(), 404)):
            self.assertEqual(exception_handler(exc, context).status_code, status, exc)

    def test_forgeries_against_a_real_key_survive_a_keyless_flood(self):
        from agent_api import views

        forged = sign(BOT, 'GET', '/agent/v1/account').rsplit('signature=', 1)[0] + 'signature=0x' + '1b' * 65
        with mock.patch('agent_api.views.KEYLESS_RECORDS_PER_MINUTE', 1):
            self.get('', token='')
            self.get('', token='', REMOTE_ADDR='10.3.0.1')  # pool used up
            self.get('account', token=forged, REMOTE_ADDR='10.3.0.2')
            self.get('account', token=forged, REMOTE_ADDR='10.3.0.3')
        forgeries = AgentApiRequest.objects.filter(claimed_address=self.key.address)
        self.assertEqual(forgeries.count(), 1)  # recorded, once a minute
        self.assertIsNone(forgeries.get().key)
        self.assertEqual(views.KEYLESS_RECORDS_PER_MINUTE, 120)

    def test_admin_request_list_has_fixed_filters_and_exact_search(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiRequestAdmin

        admin = AgentApiRequestAdmin(AgentApiRequest, AdminSite())
        boss = get_user_model().objects.create_superuser(username='boss2', password='x', firebase_uid='boss2')
        request = RequestFactory().get('/', {'status': '401'})
        request.user = boss
        AgentApiRequest.objects.create(request_id='req_a', method='GET', path='/x', status_code=401)
        AgentApiRequest.objects.create(request_id='req_b', method='GET', path='/x', status_code=200)
        changelist = admin.get_changelist_instance(request)
        self.assertEqual([r.request_id for r in changelist.get_queryset(request)], ['req_a'])
        for typed in ('abc', '418'):
            bad = RequestFactory().get('/', {'status': typed})
            bad.user = boss
            self.assertEqual(admin.get_changelist_instance(bad).get_queryset(bad).count(), 2)
        # Exact search, no iexact/UPPER(): the SQL names the column plainly.
        found, _ = admin.get_search_results(request, AgentApiRequest.objects.all(), 'req_b')
        self.assertEqual([r.request_id for r in found], ['req_b'])
        self.assertNotIn('UPPER', str(found.query))
        found, _ = admin.get_search_results(request, AgentApiRequest.objects.all(), 'REQ_B')
        self.assertEqual(list(found), [])
        found, _ = admin.get_search_results(request, AgentApiRequest.objects.all(), '²')
        self.assertEqual(list(found), [])
        # The unfiltered list of a big table counts by the planner's estimate.
        from django.db import connection

        from agent_api.admin import _EstimatedCountPaginator
        with connection.cursor() as cursor:
            cursor.execute('ANALYZE agent_api_agentapirequest')  # a real (>= 0) estimate
        with mock.patch.object(_EstimatedCountPaginator, 'EXACT_BELOW', 0):
            with self.assertNumQueries(1):  # pg_class, no COUNT(*)
                _EstimatedCountPaginator(AgentApiRequest.objects.all(), 100).count
        self.assertEqual(_EstimatedCountPaginator(AgentApiRequest.objects.filter(status_code=401), 100).count, 1)
        with mock.patch.object(_EstimatedCountPaginator, 'EXACT_BELOW', 0), \
                mock.patch.object(_EstimatedCountPaginator, 'COUNT_CAP', 0):
            self.assertEqual(_EstimatedCountPaginator(AgentApiRequest.objects.all(), 100).count, 0)  # capped
        from agent_api.admin import AgentApiKeyAdmin
        self.assertIs(AgentApiKeyAdmin.paginator, _EstimatedCountPaginator)

    def test_a_url_that_never_settles_is_not_stored(self):
        deep = 'a'
        for _ in range(12):
            deep = deep.replace('%', '%25') if '%' in deep else '%61'
        with mock.patch('agent_api.products.all_access', return_value={}):
            response = self.get('account?x=' + deep)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AgentApiRequest.objects.get().query, '[redacted: undecodable]')

    def test_a_document_found_borrowed_stops_the_key(self):
        from security.models import IdentityVerification

        IdentityVerification.all_documents.filter(user=self.user).update(status='rejected')
        self.assertEqual(self.get('account').json()['error']['code'], 'kyc_required')
        IdentityVerification.all_documents.filter(user=self.user).update(status='expired')
        with mock.patch('agent_api.products.all_access', return_value={}):
            self.assertEqual(self.get('account').status_code, 200)  # an expired one still stands

    def test_a_configuration_outage_gets_no_retry_hint(self):
        from agent_api.views import ApiError, exception_handler

        response = exception_handler(ApiError('unavailable', 503), {'request': SimpleNamespace(_request=SimpleNamespace())})
        self.assertFalse(response.has_header('Retry-After'))

    def test_a_lapsed_owners_bot_is_recorded_once_a_minute(self):
        self.smart.paid_until = timezone.now() - timedelta(minutes=1)
        self.smart.save()
        for _ in range(5):
            self.assertEqual(self.get('account').status_code, 403)
        self.assertEqual(AgentApiRequest.objects.filter(key=self.key).count(), 1)

    def test_global_budgets_never_go_over_their_limit(self):
        self.assertTrue(keys.spend_budget('t-budget', 20, 30))
        self.assertFalse(keys.spend_budget('t-budget', 20, 30))  # 40 > 30: given back
        self.assertTrue(keys.spend_budget('t-budget', 10, 30))   # exactly 30
        self.assertFalse(keys.spend_budget('t-budget', 1, 30))
        with mock.patch('django.core.cache.cache.incr', side_effect=ValueError):
            self.assertFalse(keys.spend_budget('t-budget-2', 31, 30))  # an expired counter keeps the limit
        # Lapsed between add and incr, and re-created by another request: added once more.
        real_incr = cache.incr
        calls = []

        def lapse_once(name, delta=1):
            calls.append(name)
            if len(calls) == 1:
                cache.set(name, 7, 70)  # someone else started it meanwhile
                raise ValueError
            return real_incr(name, delta)

        with mock.patch('django.core.cache.cache.incr', side_effect=lapse_once):
            self.assertTrue(keys.spend_budget('t-budget-3', 2, 30))
        self.assertEqual(cache.get(f't-budget-3:{keys._minute()}'), 9)

    def test_a_failing_ip_never_hides_a_forgery_or_a_revoked_key(self):
        for _ in range(keys.FAILED_AUTH_PER_IP_PER_MINUTE):
            self.get('account', token=sign(OTHER_BOT, 'GET', '/agent/v1/account'))
        before = AgentApiRequest.objects.count()
        forged = sign(BOT, 'GET', '/agent/v1/account').rsplit('signature=', 1)[0] + 'signature=0x' + '1b' * 65
        response = self.get('account', token=forged)
        self.assertEqual(response.json()['error']['code'], 'auth_rate_limited')
        self.assertEqual(AgentApiRequest.objects.filter(claimed_address=self.key.address).count(), 1)
        keys.revoke(self.user, None)
        self.get('account')  # the revoked key, from the failing IP
        self.assertEqual(AgentApiRequest.objects.filter(key=self.key).count(), 1)
        self.assertEqual(AgentApiRequest.objects.count(), before + 2)

    def test_a_deleted_smart_account_never_entitles(self):
        self.smart.soft_delete()
        self.assertFalse(keys.subscribed(self.user))

    def test_a_refusal_is_not_answered_without_its_row_either(self):
        from agent_api.products import ProductAccess

        with mock.patch('agent_api.products.access',
                        return_value=ProductAccess('stocks', False, False, 'No disponible en tu país.')), \
                mock.patch('agent_api.models.AgentApiRequest.objects.create', side_effect=RuntimeError('db')):
            response = self.get('markets?product=stocks')
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('país'.encode(), response.content)

    def test_no_owner_data_without_its_trail_row(self):
        with mock.patch('agent_api.products.all_access', return_value={}), \
                mock.patch('agent_api.models.AgentApiRequest.objects.create', side_effect=RuntimeError('db')):
            response = self.get('account')
        self.assertEqual((response.status_code, response.json()['error']['code']), (500, 'unavailable'))
        self.assertNotIn(b'accounts', response.content)

    def test_a_nul_in_the_url_never_takes_a_call_out_of_the_trail(self):
        self.get('account?z=%00', token=sign(OTHER_BOT, 'GET', '/agent/v1/account', 'z=%00'),
                 HTTP_USER_AGENT='bot\x00')
        keys.revoke(self.user, None)
        self.get('account?z=%00')
        rows = AgentApiRequest.objects.order_by('pk')
        self.assertEqual([r.error_code for r in rows], ['invalid_api_key', 'invalid_api_key'])
        self.assertTrue(all('\x00' not in r.query and '\x00' not in r.user_agent for r in rows))
        self.assertEqual(rows[1].key, self.key)

    def test_the_event_admin_has_fixed_filters_and_exact_search(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiKeyEventAdmin

        AgentApiKeyEvent.objects.create(user=self.user, action='refused', operation='register', code='face_required')
        admin = AgentApiKeyEventAdmin(AgentApiKeyEvent, AdminSite())
        boss = get_user_model().objects.create_superuser(username='boss3', password='x', firebase_uid='boss3')
        request = RequestFactory().get('/', {'code': 'face_required'})
        request.user = boss
        self.assertEqual(admin.get_changelist_instance(request).get_queryset(request).count(), 1)
        found, _ = admin.get_search_results(request, AgentApiKeyEvent.objects.all(), self.key.address)
        self.assertEqual({e.key_id for e in found}, {self.key.pk})
        self.assertNotIn('UPPER', str(found.query))
        self.assertNotIn('JOIN', str(found.query))

    def test_a_newline_in_the_path_still_gets_the_api_answer(self):
        from django.test import RequestFactory
        from django.urls import resolve

        for url in ('/agent/v1/account\n', '/agent/v1/\nx', '/agent\n', '/agent\r',
                    '/agent\t/v1/account', '/agent\r?k=x'):
            response = resolve(url, urlconf='config.urls_api').func(RequestFactory().get(url))
            response.render()
            self.assertIn(response.status_code, (400, 401, 404), url)
            self.assertIn(b'"error"', response.content)

    def test_header_text_that_is_not_an_address_never_breaks_the_trail(self):
        with mock.patch('agent_api.products.all_access', return_value={}):
            response = self.get('account', REMOTE_ADDR='not-an-ip', HTTP_X_REAL_IP='nope')
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(AgentApiRequest.objects.get().ip)

    def test_admin_search_for_a_huge_number_is_no_500(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiKeyEventAdmin, AgentApiRequestAdmin

        request = RequestFactory().get('/')
        for model, cls in ((AgentApiRequest, AgentApiRequestAdmin), (AgentApiKeyEvent, AgentApiKeyEventAdmin)):
            found, _ = cls(model, AdminSite()).get_search_results(request, model.objects.all(), '9' * 25)
            self.assertEqual(list(found), [])

    def test_filtered_admin_counts_are_capped(self):
        from agent_api.admin import _EstimatedCountPaginator

        for n in range(3):
            AgentApiRequest.objects.create(request_id=f'req_c{n}', method='GET', path='/x', status_code=401)
        with mock.patch.object(_EstimatedCountPaginator, 'COUNT_CAP', 2):
            self.assertEqual(_EstimatedCountPaginator(AgentApiRequest.objects.filter(status_code=401), 100).count, 2)

    def test_odd_slashes_and_case_still_reach_the_api(self):
        from django.urls import resolve

        from agent_api.views import AccountView

        for url in ('//agent/v1/account', '/AGENT/v1/account', '/agent//v1/account', '/agent/V1/Account',
                    '/agent/v1//account/'):
            self.assertIs(resolve(url, urlconf='config.urls_api').func.view_class, AccountView, url)

    def test_a_refund_lands_in_the_minute_it_was_charged(self):
        minutes = iter([100])
        with mock.patch('agent_api.keys._minute', side_effect=lambda: next(minutes)):
            self.assertTrue(keys.spend_budget('t-glob', 10, 10, 100))
            self.assertFalse(keys.spend_budgets(('t-own', 50), ('t-glob', 10), cost=5))
        self.assertTrue(keys.spend_budget('t-own', 50, 50, 100))  # nothing kept at minute 100

    def test_a_plus_in_a_path_is_kept(self):
        self.get('a+b', token='')
        self.assertEqual(AgentApiRequest.objects.get().path, '/agent/v1/a+b')

    def test_a_revoked_key_is_recorded_once_a_minute(self):
        keys.revoke(self.user, None)
        for n in range(5):
            self.assertEqual(self.get('account', REMOTE_ADDR=f'10.1.0.{n}').status_code, 401)
        self.assertEqual(AgentApiRequest.objects.filter(key=self.key).count(), 1)

    @override_settings(PERPS_ENABLED=True, PERPS_IOS_ENABLED=False, PERPS_BLOCKED_COUNTRIES='US,CA,GB,BE')
    def test_eligibility_per_product(self):
        from agent_api import products
        from cusd_plus.eligibility import PERPS_INELIGIBLE_MESSAGE

        with mock.patch('security.geo.country_of', return_value='US'):
            futuros = products.access(self.user, {}, 'futuros')
        self.assertFalse(futuros.available)
        self.assertEqual(futuros.message, PERPS_INELIGIBLE_MESSAGE)
        with override_settings(PERPS_ENABLED=False), mock.patch('security.geo.country_of', return_value='AR'):
            off = products.access(self.user, {}, 'futuros')
        # A switch that is off is not "your country".
        self.assertEqual((off.available, off.message), (False, products.UNAVAILABLE_MESSAGES['futuros']))

    @override_settings(CUSD_PLUS_STOCKS_ENABLED=True)
    def test_stock_buys_need_the_trading_rails(self):
        from agent_api import products

        with mock.patch('security.geo.country_of', return_value='AR'), \
                mock.patch('cusd_plus.schema._stock_execution_ready', return_value=False):
            stocks = products.access(self.user, {}, 'stocks')
        self.assertEqual((stocks.available, stocks.can_open, stocks.message),
                         (True, False, products.NO_OPEN_MESSAGES['stocks']))
        with mock.patch('security.geo.country_of', return_value='AR'), \
                mock.patch('cusd_plus.schema._stock_execution_ready', return_value=True):
            self.assertTrue(products.access(self.user, {}, 'stocks').can_open)

    @override_settings(CUSD_PLUS_STOCKS_ENABLED=True, CRYPTO_ENABLED=True, CRYPTO_IOS_ENABLED=False)
    def test_eligibility_for_stocks_and_crypto(self):
        from agent_api import products
        from cusd_plus.eligibility import CRYPTO_INELIGIBLE_MESSAGE, INELIGIBLE_MESSAGE, STOCK_BUY_BLOCKED_MESSAGE

        with mock.patch('security.geo.country_of', return_value='US'):
            stocks = products.access(self.user, {}, 'stocks')
        self.assertEqual((stocks.available, stocks.message), (False, INELIGIBLE_MESSAGE))
        with mock.patch('security.geo.country_of', return_value='AR'), \
                override_settings(CUSD_PLUS_STOCK_BUY_BLOCKED_COUNTRIES='AR'):
            stocks = products.access(self.user, {}, 'stocks')
        self.assertEqual((stocks.available, stocks.can_open, stocks.message), (True, False, STOCK_BUY_BLOCKED_MESSAGE))
        with mock.patch('security.geo.country_of', return_value='CU'):
            crypto = products.access(self.user, {}, 'crypto')
        self.assertEqual((crypto.available, crypto.message), (False, CRYPTO_INELIGIBLE_MESSAGE))
        with mock.patch('security.geo.country_of', return_value='AR'):
            crypto = products.access(self.user, {'HTTP_X_CONFIO_PLATFORM': 'ios'}, 'crypto')
            self.assertFalse(crypto.available)  # the app's rule sees iOS…
            self.assertTrue(products.access(self.user, {}, 'crypto').available)  # …the API drops it
        with mock.patch('security.geo.country_of', return_value='AR'):
            futuros = products.access(self.user, {'HTTP_X_CONFIO_PLATFORM': 'ios'}, 'futuros')
            self.assertFalse(futuros.available)  # the app's own check sees iOS…
            futuros = products.access(self.user, {}, 'futuros')
            self.assertTrue(futuros.available)  # …and the API drops the header first.

    def test_unavailable_product_is_403_with_the_spanish_reason(self):
        from agent_api.products import ProductAccess

        with mock.patch('agent_api.products.access',
                        return_value=ProductAccess('stocks', False, False, 'No disponible.')):
            response = self.get('markets?product=stocks')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['error'], {**response.json()['error'], 'code': 'product_not_available',
                                                    'message': 'No disponible.'})
        self.assertEqual(self.get('markets?product=bonds').json()['error']['code'], 'bad_product')

    def test_markets_and_prices(self):
        from agent_api.products import ProductAccess

        market = {'product': 'futuros', 'markets': [
            {'coin': 'BTC', 'ticker': 'BTC', 'mark_px': '91000.5'},
            {'coin': 'xyz:GOLD', 'ticker': 'GOLD', 'mark_px': '2650'}]}
        with mock.patch('agent_api.products.access', return_value=ProductAccess('futuros', True, False, 'x')), \
                mock.patch.dict('agent_api.products.MARKETS', {'futuros': lambda: dict(market)}):
            data = self.get('markets?product=futuros').json()
            prices = self.get('prices?product=futuros&symbols=gold,NOPE').json()
        self.assertEqual((len(data['markets']), data['can_open']), (2, False))
        self.assertEqual(prices['prices'], [{'symbol': 'xyz:GOLD', 'ticker': 'GOLD', 'price_usd': '2650'}])
        self.assertEqual(prices['unknown'], ['NOPE'])
        with mock.patch('agent_api.products.access', return_value=ProductAccess('futuros', True, False, 'x')):
            self.assertEqual(self.get('prices?product=futuros&symbols=,').status_code, 400)

    def test_upstream_down_is_503_never_a_price(self):
        from agent_api import products

        def down():
            raise products.UpstreamUnavailable('stocks')

        with mock.patch('agent_api.products.access', return_value=products.ProductAccess('stocks', True, True, None)), \
                mock.patch.dict('agent_api.products.MARKETS', {'stocks': down}):
            response = self.get('markets?product=stocks')
        self.assertEqual((response.status_code, response.json()['error']['code']), (503, 'upstream_unavailable'))

    def test_positions_read_both_accounts_unknown_is_null(self):
        from smart_account.assets import Asset, AssetsUnknown

        def assets_of(address):
            if address == CONTRACT:
                raise AssetsUnknown('x')
            return [Asset('cusd', 'dollar', 'cUSD', 'Confío Dollar', '0x' + '11' * 20, 5 * 10 ** 18, 18,
                          __import__('decimal').Decimal('5'), True)]

        with mock.patch('smart_account.assets.assets_of', side_effect=assets_of), \
                mock.patch('cusd_plus.perps_schema.position_rows', return_value=[]) as rows:
            data = self.get('positions').json()
        self.assertEqual(data['personal']['holdings'][0]['value_usd'], '5')
        self.assertIsNone(data['smart']['holdings'])
        self.assertEqual(data['futuros'], [])
        self.assertFalse(rows.call_args.kwargs['reconcile'])

    def test_history_csv_and_json_are_the_owners(self):
        with mock.patch('cusd_plus.trade_export.stock_rows', return_value=([], False)) as rows:
            response = self.get('history?product=stocks')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
            self.assertTrue(response.content.decode().startswith('trade_id,'))
            data = self.get('history?product=stocks&format=json').json()
        self.assertEqual((data['trades'], data['capped']), ([], False))
        user, account = rows.call_args.args
        self.assertEqual((user, account), (self.user, self.personal))
        self.assertEqual(self.get('history?product=stocks&format=xml').status_code, 400)

    def test_history_builds_one_at_a_time(self):
        cache.add(f'agent-api-history:{self.user.pk}:futuros:building', 'other', 120)
        with mock.patch('cusd_plus.trade_export.futuros_rows', return_value=([], False)) as rows:
            response = self.get('history?product=futuros')
        self.assertEqual((response.status_code, response.json()['error']['code']), (503, 'history_in_progress'))
        self.assertEqual(response['Retry-After'], '5')
        rows.assert_not_called()

    def test_history_is_built_once_per_window(self):
        with mock.patch('cusd_plus.trade_export.futuros_rows', return_value=([], False)) as rows:
            self.get('history?product=futuros')
            self.get('history?product=futuros&format=json')
        self.assertEqual(rows.call_count, 1)

    def test_history_is_not_gated_by_country(self):
        with mock.patch('agent_api.products.access', side_effect=AssertionError('no gate on history')), \
                mock.patch('cusd_plus.trade_export.futuros_rows', return_value=([], False)):
            self.assertEqual(self.get('history?product=futuros').status_code, 200)

    @override_settings(AGENT_API_RATE_LIMIT_PER_MINUTE=2)
    def test_rate_limit_per_key(self):
        with mock.patch('agent_api.products.all_access', return_value={}):
            codes = [self.get('account').status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        self.assertEqual(AgentApiRequest.objects.filter(error_code='rate_limited').count(), 1)

    @override_settings(AGENT_API_RATE_LIMIT_PER_MINUTE=1)
    def test_each_key_has_its_own_counter(self):
        other = self.make_user('other_owner', wallet='0x' + '58' * 20)
        self.verify(other)
        self.subscribe(other, contract='0x' + 'c5' * 20)
        self.register(other, OTHER_BOT)
        with mock.patch('agent_api.products.all_access', return_value={}):
            self.assertEqual(self.get('account').status_code, 200)
            self.assertEqual(self.get('account').status_code, 429)
            self.assertEqual(self.get('account', token=OTHER_BOT).status_code, 200)

    def test_failing_ip_is_cut_off_and_not_recorded(self):
        for _ in range(keys.FAILED_AUTH_PER_IP_PER_MINUTE):
            self.assertEqual(self.get('account', token=OTHER_BOT).status_code, 401)
        before = AgentApiRequest.objects.count()
        response = self.get('account', token=OTHER_BOT)
        self.assertEqual((response.status_code, response.json()['error']['code']), (429, 'auth_rate_limited'))
        self.assertEqual(AgentApiRequest.objects.count(), before)
        # A good key behind the same shared address (NAT) still works.
        with mock.patch('agent_api.products.all_access', return_value={}):
            self.assertEqual(self.get('account').status_code, 200)

    @override_settings(AGENT_API_RATE_LIMIT_PER_MINUTE=3)
    def test_refused_owner_is_rate_limited_too(self):
        self.smart.paid_until = timezone.now() - timedelta(minutes=1)
        self.smart.save()
        codes = [self.get('account').json()['error']['code'] for _ in range(6)]
        self.assertEqual(codes, ['subscription_required'] * 3 + ['rate_limited'] * 3)
        # One subscription_required and one rate_limited row a minute.
        self.assertEqual(AgentApiRequest.objects.filter(key=self.key).count(), 2)

    def test_ipv6_is_bounded_per_64(self):
        self.assertEqual(keys._ip_bucket('2001:db8:1:2:aaaa::1'), keys._ip_bucket('2001:db8:1:2:bbbb::9'))
        self.assertNotEqual(keys._ip_bucket('2001:db8:1:3::1'), keys._ip_bucket('2001:db8:1:2::1'))
        self.assertEqual(keys._ip_bucket('10.0.0.1'), '10.0.0.1')

    def test_options_does_not_describe_the_views(self):
        response = self.call('options', '')
        self.assertEqual(response.status_code, 405)
        self.assertNotIn(b'what the API offers', response.content)
        self.assertEqual(self.call('options', 'account').status_code, 405)

    def test_position_rows_serialise(self):
        from datetime import datetime, timezone as dt_timezone

        from agent_api.products import _graphene_dict
        from cusd_plus.perps_schema import PerpPositionType

        row = PerpPositionType(id=7, coin='BTC', ticker='BTC', name='Bitcoin', asset_class='crypto', side='long',
                               leverage=5, margin_usd=10.1, state='open', next_action='manage',
                               unrealized_pnl_usd=-0.25, created_at=datetime(2026, 11, 1, tzinfo=dt_timezone.utc))
        data = _graphene_dict(row)
        self.assertEqual((data['margin_usd'], data['unrealized_pnl_usd'], data['created_at'], data['costs']),
                         ('10.1', '-0.25', '2026-11-01T00:00:00+00:00', None))
        __import__('json').dumps(data)

    def test_unknown_paths_are_json_404_and_docs_need_no_key(self):
        from django.test import RequestFactory
        from django.urls import resolve

        for path in ('/v1/orderz', '/v1/account/extra', '/v2/account', ''):
            url = '/agent' + path
            request = RequestFactory().get(url)
            response = resolve(url, urlconf='config.urls_api').func(request)
            response.render()
            self.assertEqual(response.status_code, 404, path)
            self.assertIn(b'"not_found"', response.content)
        self.assertTrue(AgentApiRequest.objects.filter(path='/agent/v1/orderz', status_code=404).exists())
        docs = self.get('', token='')
        self.assertEqual(docs.status_code, 200)
        self.assertEqual(docs.json()['version'], 'v1')
        with mock.patch('agent_api.products.all_access', return_value={}):
            self.assertEqual(self.get('account/').status_code, 200)

    def test_purge_keeps_recent_requests(self):
        from agent_api.tasks import purge_requests

        old = AgentApiRequest.objects.create(request_id='req_old', method='GET', path='/x', status_code=200)
        AgentApiRequest.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=400))
        AgentApiRequest.objects.create(request_id='req_new', method='GET', path='/x', status_code=200)
        refused = AgentApiKeyEvent.objects.create(user=self.user, action='refused', operation='register', code='x')
        issued = AgentApiKeyEvent.objects.filter(action='issued').first()
        AgentApiKeyEvent.objects.filter(pk__in=[refused.pk, issued.pk]).update(
            created_at=timezone.now() - timedelta(days=400))
        keyless = AgentApiRequest.objects.create(request_id='req_keyless', method='GET', path='/x', status_code=404)
        AgentApiRequest.objects.filter(pk=keyless.pk).update(created_at=timezone.now() - timedelta(days=40))
        AgentApiKeyEvent.objects.filter(pk=issued.pk).update(ip='10.0.0.9', user_agent='okhttp')
        guess = AgentApiRequest.objects.create(request_id='req_guess', method='GET', path='/x', status_code=401,
                                               claimed_address=self.key.address)
        AgentApiRequest.objects.filter(pk=guess.pk).update(created_at=timezone.now() - timedelta(days=40))
        AgentApiKey.objects.filter(pk=self.key.pk).update(last_used_at=timezone.now() - timedelta(days=400),
                                                          last_used_ip='10.0.0.1')
        self.assertEqual(purge_requests(), 3)
        # A forgery against a real key stays the full time; an old last-used address goes.
        self.assertTrue(AgentApiRequest.objects.filter(pk=guess.pk).exists())
        self.assertIsNone(AgentApiKey.objects.get(pk=self.key.pk).last_used_ip)
        # The key's own history stays, without its address.
        kept = AgentApiKeyEvent.objects.get(pk=issued.pk)
        self.assertEqual((kept.ip, kept.user_agent), (None, ''))
        self.assertFalse(AgentApiKeyEvent.objects.filter(pk=refused.pk).exists())
        self.assertEqual(sorted(AgentApiRequest.objects.values_list('request_id', flat=True)), ['req_guess', 'req_new'])

    def test_answers_are_never_cached_for_someone_else(self):
        with mock.patch('agent_api.products.all_access', return_value={}):
            response = self.get('account')
        self.assertEqual(response['Cache-Control'], 'no-store, private')
        self.assertIn('Authorization', response['Vary'])
        with mock.patch('cusd_plus.trade_export.stock_rows', return_value=([], False)):
            self.assertEqual(self.get('history?product=stocks')['Cache-Control'], 'no-store, private')

    def test_futuros_reads_have_a_global_weight_budget(self):
        from agent_api import products

        live = mock.MagicMock()
        # One open position on the xyz dex, one closed on core: 2 dexes x 2 + 1 open x 20,
        # and the contexts of both dexes are cached (a failed dex never is: +20 each time).
        live.exclude.return_value.values_list.return_value = [('xyz', 'open'), ('', 'closed')]
        cache.set('perps_ctx:core', {}, 60)
        cache.set('perps_ctx:xyz', {}, 60)
        with mock.patch('blockchain.models.PerpPosition.objects.filter', return_value=live):
            self.assertEqual(products.futuros_read_weight(self.user, WALLET), 24)
            cache.delete('perps_ctx:xyz')
            self.assertEqual(products.futuros_read_weight(self.user, WALLET), 44)
            cache.set('perps_ctx:xyz', {}, 60)
        with mock.patch('agent_api.products.FUTUROS_WEIGHT_PER_MINUTE', 30), \
                mock.patch('smart_account.assets.assets_of', return_value=[]), \
                mock.patch('cusd_plus.perps_schema.position_rows', return_value=[]) as rows:
            # No live position: Hyperliquid is not read, the budget is not spent.
            for _ in range(3):
                self.assertEqual(products.positions(self.user)['futuros'], [])
                cache.delete(f'agent-api-positions:{self.user.pk}')
            with mock.patch('blockchain.models.PerpPosition.objects.filter', return_value=live):
                self.assertEqual(products.positions(self.user)['futuros'], [])  # 24 of 30
                cache.delete(f'agent-api-positions:{self.user.pk}')
                self.assertIsNone(products.positions(self.user)['futuros'])  # 48 > 30: unknown
        self.assertEqual(rows.call_count, 4)
        cache.clear()

    def test_one_owner_never_uses_the_whole_budget(self):
        from agent_api import products

        with mock.patch('smart_account.assets.assets_of', return_value=[]) as reads:
            for _ in range(products.HOLDINGS_READS_PER_OWNER_PER_MINUTE + 3):
                products._holdings(self.user, WALLET)
        self.assertEqual(reads.call_count, products.HOLDINGS_READS_PER_OWNER_PER_MINUTE)
        other = self.make_user('another', wallet='0x' + '5a' * 20)
        with mock.patch('smart_account.assets.assets_of', return_value=[]) as theirs:
            self.assertEqual(products._holdings(other, WALLET), [])
        self.assertEqual(theirs.call_count, 1)  # another owner still reads
        cache.clear()

    def test_scoped_ipv6_is_not_an_address_for_the_trail(self):
        from agent_api.views import valid_ip

        self.assertIsNone(valid_ip('fe80::1%eth0'))
        self.assertEqual(valid_ip('2001:db8::1'), '2001:db8::1')

    def test_key_admin_search_is_exact(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiKeyAdmin

        admin = AgentApiKeyAdmin(AgentApiKey, AdminSite())
        request = RequestFactory().get('/')
        found, _ = admin.get_search_results(request, AgentApiKey.objects.all(), self.key.address[:6])
        self.assertEqual(list(found), [])
        found, _ = admin.get_search_results(request, AgentApiKey.objects.all(), BOT.address)  # checksummed
        self.assertEqual(list(found), [self.key])
        self.assertNotIn('JOIN', str(found.query))
        self.assertEqual(AgentApiKeyAdmin.sortable_by, ('id',))

    def test_holdings_reads_have_a_global_budget(self):
        from agent_api import products

        with mock.patch('agent_api.products.HOLDINGS_READS_PER_MINUTE', 2), \
                mock.patch('smart_account.assets.assets_of', return_value=[]) as reads, \
                mock.patch('cusd_plus.perps_schema.position_rows', return_value=[]):
            first = products.positions(self.user)
            cache.delete(f'agent-api-positions:{self.user.pk}')
            second = products.positions(self.user)
        self.assertEqual((first['personal']['holdings'], first['smart']['holdings']), ([], []))
        self.assertEqual((second['personal']['holdings'], second['smart']['holdings']), (None, None))
        self.assertEqual(reads.call_count, 2)
        cache.clear()

    def test_cached_answers_are_per_owner(self):
        other = self.make_user('owner_b', wallet='0x' + '5b' * 20)
        self.verify(other)
        self.subscribe(other, contract='0x' + 'c6' * 20)
        self.register(other, OTHER_BOT)
        other_token = OTHER_BOT
        with mock.patch('smart_account.assets.assets_of', return_value=[]), \
                mock.patch('cusd_plus.perps_schema.position_rows', return_value=[]), \
                mock.patch('cusd_plus.trade_export.stock_rows',
                           side_effect=lambda user, account: ([{'trade_id': f'u{user.pk}'}], False)):
            mine = self.get('positions').json()
            theirs = self.get('positions', token=other_token).json()
            my_history = self.get('history?product=stocks&format=json').json()
            their_history = self.get('history?product=stocks&format=json', token=other_token).json()
        self.assertEqual((mine['personal']['address'], theirs['personal']['address']), (WALLET, '0x' + '5b' * 20))
        self.assertEqual(my_history['trades'][0]['trade_id'], f'u{self.user.pk}')
        self.assertEqual(their_history['trades'][0]['trade_id'], f'u{other.pk}')

    def test_the_redis_lock_branch_is_used_and_released(self):
        from agent_api import products

        released = []

        class RedisLikeCache:
            def __init__(self, real):
                self._real = real

            def __getattr__(self, name):
                return getattr(self._real, name)

            def lock(self, key, timeout=None, blocking_timeout=None):
                class Lock:
                    def acquire(self, blocking=False):
                        return True

                    def release(self):
                        released.append(key)
                return Lock()

        with mock.patch('django.core.cache.cache', RedisLikeCache(cache)), \
                mock.patch('smart_account.assets.assets_of', return_value=[]), \
                mock.patch('cusd_plus.perps_schema.position_rows', return_value=[]):
            products.positions(self.user)
        self.assertEqual(released, [f'agent-api-positions:{self.user.pk}:building'])
        cache.clear()

    def test_positions_build_one_at_a_time(self):
        cache.add(f'agent-api-positions:{self.user.pk}:building', 'other', 60)
        response = self.get('positions')
        self.assertEqual((response.status_code, response.json()['error']['code']), (503, 'positions_in_progress'))
        cache.set(f'agent-api-positions:{self.user.pk}:last', {'as_of': 'x'}, 60)
        self.assertEqual(self.get('positions').json(), {'as_of': 'x'})  # the last copy while one builds
        cache.clear()

    def test_positions_are_cached_unknown_shorter(self):
        with mock.patch('smart_account.assets.assets_of', return_value=[]), \
                mock.patch('cusd_plus.perps_schema.position_rows', return_value=None) as rows:
            self.assertIsNone(self.get('positions').json()['futuros'])
            self.get('positions')
        # Unknown is kept too (briefly), so failing upstreams get no retry storm.
        self.assertEqual(rows.call_count, 1)
        cache.delete(f'agent-api-positions:{self.user.pk}')
        from agent_api import products
        for answer, ttl in ((None, products.POSITIONS_UNKNOWN_CACHE_SECONDS), ([], products.POSITIONS_CACHE_SECONDS)):
            cache.clear()  # the cache and this minute's per-owner budgets
            with mock.patch('smart_account.assets.assets_of', return_value=[]), \
                    mock.patch('cusd_plus.perps_schema.position_rows', return_value=answer), \
                    mock.patch('django.core.cache.cache.set') as setter:
                products.positions(self.user)
            main = [c for c in setter.call_args_list if c.args[0] == f'agent-api-positions:{self.user.pk}']
            self.assertEqual(main[0].kwargs['timeout'], ttl)
        cache.delete(f'agent-api-positions:{self.user.pk}')
        with mock.patch('smart_account.assets.assets_of', return_value=[]), \
                mock.patch('cusd_plus.perps_schema.position_rows', return_value=[]) as rows:
            first = self.get('positions').json()
            second = self.get('positions').json()
        self.assertEqual(rows.call_count, 1)
        self.assertEqual(first['as_of'], second['as_of'])

    def test_write_methods_are_refused(self):
        response = self.call('post', 'account')
        self.assertEqual(response.status_code, 405)
        self.assertEqual(self.call('delete', 'orders').status_code, 405)


ORDER = {'client_order_id': 'bot-1', 'product': 'stocks', 'side': 'buy', 'symbol': 'tsla', 'amount_usd': '20.00'}


class OrderTests(ApiCalls):
    """POST /agent/v1/orders: a signed body, the hands-off path, the full fee."""

    def setUp(self):
        super().setUp()
        from smart_account import hands_off

        from agent_api.products import ProductAccess

        self.access = ProductAccess('stocks', True, True, None)
        self.route = hands_off.Route('go')
        self.scheduled = []
        for target, kwargs in (
                ('agent_api.products.access', {'side_effect': lambda user, meta, product: self.access}),
                ('smart_account.hands_off.enabled', {'return_value': True}),
                ('smart_account.hands_off.route', {'side_effect': lambda *a, **k: self.route}),
                ('smart_account.relay_trades.asset_token', {'return_value': '0x' + '7a' * 20}),
                ('smart_account.assets.stock_registry', {'return_value': {
                    'TSLAon': {'address': '0x' + '7a' * 20}, 'ONon': {'address': '0x' + '7b' * 20}}}),
                ('assistant.trades.buy_floor', {'return_value': __import__('decimal').Decimal('1.01')}),
                ('smart_account.relay_trades.schedule', {'side_effect': lambda pk, countdown=2: self.scheduled.append(pk)})):
            patcher = mock.patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def order(self, **changes):
        return self.post('orders', {**ORDER, **changes})

    def test_an_order_runs_the_hands_off_path_as_the_api(self):
        from smart_account.models import SmartRelayTrade

        from agent_api.models import AgentApiOrder

        response = self.order()
        self.assertEqual(response.status_code, 202, response.content)
        data = response.json()
        self.assertEqual((data['status'], data['symbol'], data['side'], data['amount_usd'], data['fee_bps']),
                         ('pending', 'TSLA', 'buy', '20.00', 90))
        trade = SmartRelayTrade.objects.get()
        self.assertEqual((trade.source, trade.nonce, trade.ticker, trade.conversation_id, trade.user),
                         ('api', 'api:bot-1', 'TSLA', None, self.user))
        self.assertEqual(self.scheduled, [trade.pk])
        placed = AgentApiOrder.objects.get()
        record = AgentApiRequest.objects.get(path='/agent/v1/orders')
        # Which key and which signed request made it.
        self.assertEqual((placed.key, placed.trade, placed.request_id), (self.key, trade, record.request_id))
        self.assertEqual((record.status_code, record.method), (202, 'POST'))
        self.assertEqual(data['id'], str(trade.internal_id))

    def test_a_copy_of_a_refused_order_stays_refused(self):
        from smart_account import hands_off

        body = {**ORDER, 'client_order_id': 'later'}
        raw = __import__('json').dumps(body).encode()
        header = sign(BOT, 'POST', '/agent/v1/orders', '', raw)
        self.route = hands_off.Route('cap')
        first = self.call('post', 'orders', token=header, body=raw)
        self.assertEqual(first.json()['error']['code'], 'over_weekly_limit')
        # The reason clears; someone resends the very same signed request: refused again, nothing placed.
        self.route = hands_off.Route('go')
        copy = self.call('post', 'orders', token=header, body=raw)
        self.assertEqual((copy.status_code, copy.json()['error']['code']), (409, 'over_weekly_limit'))
        from smart_account.models import SmartRelayTrade
        self.assertFalse(SmartRelayTrade.objects.exists())
        # The bot itself, signing anew (a later timestamp) with the same id, places it.
        import time
        self.assertEqual(self.call('post', 'orders', body=raw, timestamp=int(time.time()) + 1).status_code, 202)

    def test_the_open_order_bound_is_counted_again_under_the_lock(self):
        # Free before the lock; full once counted under it (a parallel order got in between).
        with mock.patch('agent_api.orders._too_many', side_effect=[False, True]), \
                mock.patch('agent_api.keys._lock_user') as lock:
            response = self.order(client_order_id='raced')
        self.assertEqual((response.status_code, response.json()['error']['code']), (429, 'too_many_open_orders'))
        lock.assert_called_once_with(self.user.pk)
        from smart_account.models import SmartRelayTrade
        self.assertFalse(SmartRelayTrade.objects.exists())

    def test_revoking_the_key_stops_its_unsent_orders(self):
        from smart_account.models import SmartRelayTrade

        placed = self.order().json()
        sent = self.order(client_order_id='sent-one').json()
        SmartRelayTrade.objects.filter(internal_id=sent['id']).update(status='sent')
        keys.revoke(self.user, None)
        self.assertEqual(SmartRelayTrade.objects.get(internal_id=placed['id']).status, 'cancelled')
        # One already broadcast is left to its receipt.
        self.assertEqual(SmartRelayTrade.objects.get(internal_id=sent['id']).status, 'sent')
        self.key = self.register(self.user, BOT2)
        self.bot = BOT2
        # The orders stay the owner's to read, with the reason.
        from agent_api.models import AgentApiOrder
        cancelled = __import__('agent_api.orders', fromlist=['as_dict']).as_dict(
            AgentApiOrder.objects.get(client_order_id='bot-1'))
        self.assertEqual((cancelled['status'], cancelled['error_code']), ('cancelled', 'key_revoked'))
        self.assertIn('revocó', cancelled['message'])

    def test_a_key_revoked_mid_request_places_nothing(self):
        real_route = self.route

        def route_then_revoke(*a, **k):
            keys.revoke(self.user, None)
            return real_route

        with mock.patch('smart_account.hands_off.route', side_effect=route_then_revoke):
            response = self.order()
        self.assertEqual((response.status_code, response.json()['error']['code']), (401, 'invalid_api_key'))
        from smart_account.models import SmartRelayTrade
        self.assertFalse(SmartRelayTrade.objects.exists())

    def test_a_copy_in_flight_is_refused(self):
        from django.core.cache import cache as real_cache

        raw = __import__('json').dumps(ORDER).encode()
        header = sign(BOT, 'POST', '/agent/v1/orders', '', raw)
        with mock.patch.object(real_cache, 'add', return_value=False), \
                mock.patch.object(real_cache, 'get', side_effect=lambda name, *a: (
                    ('in_progress',) if name.startswith('agent-api-refused-order:') else None)):
            response = self.call('post', 'orders', token=header, body=raw)
        self.assertEqual((response.status_code, response.json()['error']['code']), (409, 'order_in_progress'))

    def test_the_same_client_order_id_is_the_same_order(self):
        first = self.order().json()
        again = self.order()
        self.assertEqual((again.status_code, again.json()['id']), (200, first['id']))
        other = self.order(amount_usd='21.00')
        self.assertEqual((other.status_code, other.json()['error']['code']), (409, 'client_order_id_reused'))
        from smart_account.models import SmartRelayTrade
        self.assertEqual(SmartRelayTrade.objects.count(), 1)

    def test_bad_orders_are_refused_before_anything_is_read(self):
        cases = (({'product': 'futuros'}, 'futuros_orders_not_available'), ({'product': 'gold'}, 'bad_order'),
                 ({'side': 'hold'}, 'bad_order'), ({'symbol': 'NOPE'}, 'bad_symbol'), ({'symbol': 7}, 'bad_symbol'),
                 ({'amount_usd': '1.005'}, 'bad_amount'), ({'amount_usd': '-5'}, 'bad_amount'),
                 ({'amount_usd': 'NaN'}, 'bad_amount'), ({'amount_usd': True}, 'bad_amount'),
                 ({'amount_usd': '0.50'}, 'below_minimum'), ({'amount_usd': '1000000.00'}, 'above_maximum'),
                 ({'sell_all': True}, 'bad_order'), ({'side': 'sell', 'sell_all': True}, 'bad_order'),
                 ({'client_order_id': ''}, 'bad_client_order_id'),
                 ({'client_order_id': 'x' * 37}, 'bad_client_order_id'),
                 ({'client_order_id': 'a b'}, 'bad_client_order_id'), ({'extra': 1}, 'bad_order'))
        for change, code in cases:
            response = self.order(**change)
            self.assertEqual((response.status_code, response.json()['error']['code']), (400, code), change)
        for raw in (b'not json', b'[]', b'\xff'):
            self.assertEqual(self.post('orders', raw).json()['error']['code'], 'bad_order')
        from smart_account.models import SmartRelayTrade
        self.assertFalse(SmartRelayTrade.objects.exists())

    def test_a_sell_and_a_sell_all(self):
        sell = self.order(client_order_id='s1', side='sell', amount_usd='5.00').json()
        self.assertEqual((sell['side'], sell['amount_usd']), ('sell', '5.00'))
        everything = self.order(client_order_id='s2', side='sell', amount_usd=None, sell_all=True)
        self.assertEqual((everything.status_code, everything.json()['sell_all']), (202, True))
        body = {k: v for k, v in ORDER.items() if k != 'amount_usd'}
        everything = self.post('orders', {**body, 'client_order_id': 's3', 'side': 'sell', 'sell_all': True})
        self.assertEqual((everything.status_code, everything.json()['amount_usd']), (202, None))
        # A buy always names its amount.
        self.assertEqual(self.post('orders', {**body, 'client_order_id': 's4'}).json()['error']['code'], 'bad_amount')

    def test_the_route_says_why_it_cannot_go(self):
        from smart_account import hands_off

        for code, status, error in (('cap', 409, 'over_weekly_limit'), ('no_rule', 409, 'trade_rule_required'),
                                    ('topup', 409, 'insufficient_dollars'), ('move', 409, 'insufficient_dollars'),
                                    ('migrate', 409, 'account_upgrade_required'),
                                    ('personal', 409, 'not_held'), ('off', 503, 'orders_unavailable')):
            self.route = hands_off.Route(code)
            response = self.order(client_order_id=f'r-{code}')
            self.assertEqual((response.status_code, response.json()['error']['code']), (status, error), code)

    def test_the_products_own_rules_apply(self):
        from agent_api.products import ProductAccess

        self.access = ProductAccess('stocks', True, False, 'No puedes comprar acciones desde tu país.')
        response = self.order()
        self.assertEqual((response.status_code, response.json()['error']['code']), (403, 'product_not_available'))
        self.assertIn('país', response.json()['error']['message'])
        # Selling what you hold stays possible while the market is readable.
        self.assertEqual(self.order(client_order_id='s1', side='sell', amount_usd='5.00').status_code, 202)
        self.access = ProductAccess('stocks', False, False, 'No disponible.')
        self.assertEqual(self.order(client_order_id='s2', side='sell', amount_usd='5.00').status_code, 403)

    def test_dormant_hands_off_takes_no_orders(self):
        with mock.patch('smart_account.hands_off.enabled', return_value=False):
            response = self.order()
        self.assertEqual((response.status_code, response.json()['error']['code']), (503, 'orders_unavailable'))

    def test_open_orders_are_bounded(self):
        from agent_api import orders

        for n in range(orders.MAX_OPEN_ORDERS):
            self.assertEqual(self.order(client_order_id=f'o{n}').status_code, 202)
        response = self.order(client_order_id='one-more')
        self.assertEqual((response.status_code, response.json()['error']['code']), (429, 'too_many_open_orders'))
        # Asking about one already placed is no new order.
        self.assertEqual(self.order(client_order_id='o0').status_code, 200)

    def test_crypto_orders_are_the_hands_off_pair(self):
        from agent_api.products import ProductAccess

        self.access = ProductAccess('crypto', True, True, None)
        ok = self.order(product='crypto', symbol='btcb', client_order_id='c1')
        self.assertEqual((ok.status_code, ok.json()['symbol'], ok.json()['product']), (202, 'BTCB', 'crypto'))
        self.assertEqual(self.order(product='crypto', symbol='ETH', client_order_id='c2').json()['error']['code'],
                         'bad_symbol')

    def test_orders_are_read_back_by_their_owner_only(self):
        from smart_account.models import SmartRelayTrade

        placed = self.order().json()
        self.assertEqual(self.get(f"orders/{placed['id']}").json()['client_order_id'], 'bot-1')
        self.assertEqual(self.get('orders?client_order_id=bot-1').json()['id'], placed['id'])
        self.assertEqual([o['id'] for o in self.get('orders').json()['orders']], [placed['id']])
        SmartRelayTrade.objects.update(status='failed', error_code='fee_not_full')
        failed = self.get(f"orders/{placed['id']}").json()
        self.assertEqual((failed['status'], failed['error_code']), ('failed', 'fee_not_full'))
        self.assertIn('0,9%', failed['message'])
        other = self.make_user('order_other', wallet='0x' + '5e' * 20)
        self.verify(other)
        self.subscribe(other, contract='0x' + 'c8' * 20)
        self.register(other, OTHER_BOT)
        self.assertEqual(self.get(f"orders/{placed['id']}", token=OTHER_BOT).status_code, 404)
        self.assertEqual(self.get('orders', token=OTHER_BOT).json()['orders'], [])
        self.assertEqual(self.get('orders/not-a-uuid').status_code, 404)

    def test_a_filled_order_says_what_it_cost(self):
        from smart_account.models import SmartRelayTrade

        placed = self.order().json()
        SmartRelayTrade.objects.update(status='done', amount_in=str(20 * 10 ** 18), amount_out='1', tx_hash='0xab')
        with mock.patch('smart_account.chain.cusd_plus_address', return_value='0x' + 'a1' * 20), \
                mock.patch('smart_account.hands_off.dollar_usd', return_value=__import__('decimal').Decimal('20.1234')):
            filled = self.get(f"orders/{placed['id']}").json()
        self.assertEqual((filled['status'], filled['dollars_usd'], filled['tx_hash'], filled['fee_bps']),
                         ('filled', '20.12', '0xab', 90))

    def test_the_order_admin_renders(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiOrderAdmin
        from agent_api.models import AgentApiOrder

        self.order()
        boss = get_user_model().objects.create_superuser(username='boss_o', password='x', firebase_uid='boss_o')
        admin = AgentApiOrderAdmin(AgentApiOrder, AdminSite())
        request = RequestFactory().get('/')
        request.user = boss
        found, _ = admin.get_search_results(request, AgentApiOrder.objects.all(), AgentApiOrder.objects.get().request_id)
        self.assertEqual(found.count(), 1)
        self.assertFalse(admin.has_change_permission(request))


@override_settings(ALLOWED_HOSTS=['api.confio.lat', 'confio.lat', 'testserver'], API_HOST='api.confio.lat')
class MiddlewareStackTests(TransactionTestCase):
    """Through the project's whole middleware stack and URLconf (autocommit,
    so its close_old_connections does not drop a test transaction)."""

    API = {'HTTP_HOST': 'api.confio.lat'}

    def test_json_through_the_stack(self):
        response = self.client.get('/agent/v1/', **self.API)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['version'], 'v1')
        self.assertEqual(response['Cache-Control'], 'no-store, private')
        response = self.client.get('/agent/v1/account', **self.API)
        self.assertEqual((response.status_code, response.json()['error']['code']), (401, 'invalid_api_key'))
        response = self.client.get('/agent', **self.API)
        self.assertEqual((response.status_code, response.json()['error']['code']), (404, 'not_found'))
        self.assertEqual(AgentApiRequest.objects.count(), 3)

    def test_the_api_host_serves_nothing_else_and_the_app_host_no_agent_api(self):
        for path in ('/graphql/', '/robots.txt', '/', '/api/agent/v1/', '/portal/login/', '/index.html',
                     '/static/x.js', '/agentx'):
            response = self.client.get(path, **self.API)
            self.assertEqual((path, response.status_code), (path, 404))
            self.assertEqual(response.json()['error']['code'], 'not_found')
        self.assertEqual(AgentApiRequest.objects.count(), 0)  # a scanner's paths are never the agent API's rows
        # The website's own files (WhiteNoise answers before any URLconf) never on the API host.
        with mock.patch('whitenoise.middleware.WhiteNoiseMiddleware.__call__') as whitenoise:
            self.assertEqual(self.client.get('/robots.txt', **self.API).status_code, 404)
        whitenoise.assert_not_called()
        # The FQDN form is the same host (Django's host check accepts it).
        response = self.client.get('/agent/v1/', HTTP_HOST='api.confio.lat.')
        self.assertEqual(response.json()['version'], 'v1')
        self.assertEqual(self.client.get('/graphql/', HTTP_HOST='api.confio.lat.').status_code, 404)
        # The app's host: the old path says where the API is now, for every method, never the website's page.
        for method, path in (('get', '/api/agent/v1/account'), ('post', '/api/agent/v1/orders'),
                             ('get', '/agent/v1/positions'), ('post', '/agent/v1/orders'), ('get', '/Agent')):
            response = getattr(self.client, method)(path, HTTP_HOST='confio.lat')
            self.assertEqual(response.status_code, 410)
            self.assertEqual(response.json()['error']['base_url'], 'https://api.confio.lat/agent/v1/')

    def test_a_signed_post_reaches_the_view_through_the_stack(self):
        # No CSRF token, no session: the signature is the only credential, and
        # an unknown key's order is the API's own JSON 401 (never a CSRF 403).
        body = b'{"client_order_id":"x1","product":"stocks","side":"buy","symbol":"TSLA","amount_usd":"5.00"}'
        header = sign(OTHER_BOT, 'POST', '/agent/v1/orders', '', body)
        response = self.client.post('/agent/v1/orders', data=body, content_type='application/json',
                                    HTTP_AUTHORIZATION=header, **self.API)
        self.assertEqual((response.status_code, response.json()['error']['code']), (401, 'invalid_api_key'))


@override_settings(ALLOWED_HOSTS=['testnet.confio.lat'], API_HOST='')
class OffMainnetHostTests(TransactionTestCase):
    """Off mainnet (these tests run with CONFIO_ENV=testnet, so no API_HOST): the agent API is on the app's own
    host, and its docs say so (never prod's api.confio.lat)."""

    def test_the_app_host_serves_the_agent_api(self):
        from django.conf import settings as live

        self.assertEqual(live.API_HOST, '')
        response = self.client.get('/agent/v1/', HTTP_HOST='testnet.confio.lat')
        self.assertEqual(response.json()['version'], 'v1')
        response = self.client.get('/api/agent/v1/', HTTP_HOST='testnet.confio.lat')
        self.assertEqual(response.json()['error']['base_url'], 'https://testnet.confio.lat/agent/v1/')


class AdminPagesTests(TestCase):
    """Every agent_api admin page renders (through the real admin, the
    templates and the project URLconf: reverse() included)."""

    def test_reverse_still_works_everywhere(self):
        from django.urls import reverse

        self.assertEqual(reverse('robots_txt'), '/robots.txt')
        self.assertEqual(reverse('agent_api_docs', urlconf='config.urls_api'), '/agent/v1')
        self.assertEqual(reverse('agent_api_account', urlconf='config.urls_api'), '/agent/v1/account')

    def test_changelists_and_change_forms_render(self):
        from django.conf import settings
        from django.test import RequestFactory
        from django.urls import reverse

        from config.admin_dashboard import confio_admin_site

        boss = get_user_model().objects.create_superuser(username='boss9', password='x', firebase_uid='boss9')
        key = AgentApiKey.objects.create(user=boss, address='0x' + 'e' * 40)
        AgentApiKeyEvent.objects.create(key=key, user=boss, action='refused', operation='register', code='no_key')
        AgentApiRequest.objects.create(request_id='req_page', method='GET', path='/x', status_code=401,
                                       error_code='invalid_api_key')
        queries = ({}, {'status': '401', 'error': 'invalid_api_key'}, {'code': 'no_key', 'action__exact': 'refused'},
                   {'q': '0x' + 'e' * 40}, {'o': '3'}, {'revoked_reason__exact': 'admin'}, {'state': 'live'})
        from django.contrib.messages.middleware import MessageMiddleware
        from django.contrib.sessions.middleware import SessionMiddleware

        def admin_request(params):
            request = RequestFactory().get('/', params)
            request.user = boss
            boss.is_verified = lambda: True  # django_otp's OTPMiddleware sets it on real requests
            SessionMiddleware(lambda r: None).process_request(request)
            MessageMiddleware(lambda r: None).process_request(request)
            return request

        for model, obj in ((AgentApiKey, key), (AgentApiKeyEvent, AgentApiKeyEvent.objects.get()),
                           (AgentApiRequest, AgentApiRequest.objects.get())):
            model_admin = confio_admin_site._registry[model]
            for params in queries:
                allowed = all(model_admin.lookup_allowed(k, v, None) for k, v in params.items() if k not in ('q', 'o'))
                if not allowed:
                    continue
                response = model_admin.changelist_view(admin_request(params))
                response.render()
                self.assertEqual(response.status_code, 200, (model.__name__, params))
            response = model_admin.change_view(admin_request({}), str(obj.pk))
            response.render()
            self.assertEqual(response.status_code, 200, model.__name__)
        self.assertTrue(settings.ADMIN_PATH)
        self.assertTrue(reverse(f'{confio_admin_site.name}:agent_api_agentapirequest_changelist'))


class MarketBuilderTests(TestCase):
    """The real builders over mocked upstreams: plain decimal strings, no
    float noise, and an upstream failure is never an empty market."""

    def setUp(self):
        # One fixed minute for the budget counters (as Base does).
        patcher = mock.patch('agent_api.keys._minute', mock.Mock(return_value=29_000_000))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_futuros(self):
        from agent_api import products
        from cusd_plus import hyperliquid

        market = SimpleNamespace(coin='BTC', dex='', ticker='BTC', name='Bitcoin', asset_class='crypto',
                                 max_leverage=40, only_isolated=False, sz_decimals=5, taker_fee_rate=0.00045)
        with mock.patch('cusd_plus.perps_catalog.markets', return_value=[market]), \
                mock.patch('cusd_plus.perps_market_data.all_contexts',
                           return_value={'BTC': {'mark_px': '91000.10', 'funding': '0.0000125'}}), \
                mock.patch('cusd_plus.perps_market_data.day_change_pct', return_value=1.5):
            data = products.futuros_markets()
            row = data['markets'][0]
        self.assertFalse(data['partial'])
        unpriced = SimpleNamespace(coin='DOGE', dex='', ticker='DOGE', name='Doge', asset_class='crypto',
                                   max_leverage=5, only_isolated=False, sz_decimals=0, taker_fee_rate=0.00045)
        other_dex = SimpleNamespace(coin='xyz:GOLD', dex='xyz', ticker='GOLD', name='Gold', asset_class='commodity',
                                    max_leverage=5, only_isolated=False, sz_decimals=2, taker_fee_rate=0.00045)
        with mock.patch('cusd_plus.perps_catalog.markets', return_value=[market, unpriced]), \
                mock.patch('cusd_plus.perps_market_data.all_contexts', return_value={'BTC': {'mark_px': '1'}}):
            self.assertFalse(products.futuros_markets()['partial'])  # one unpriced market on a read dex
        with mock.patch('cusd_plus.perps_catalog.markets', return_value=[market, other_dex]), \
                mock.patch('cusd_plus.perps_market_data.all_contexts', return_value={'BTC': {'mark_px': '1'}}):
            self.assertTrue(products.futuros_markets()['partial'])  # the xyz dex was not read
        self.assertEqual((row['mark_px'], row['funding_rate'], row['taker_fee_rate'], row['day_change_pct']),
                         ('91000.1', '0.0000125', '0.00045', '1.5'))
        # Hyperliquid down: all_contexts swallows each dex and returns nothing.
        with mock.patch('cusd_plus.perps_catalog.markets', return_value=[market]), \
                mock.patch('cusd_plus.perps_market_data.contexts', side_effect=hyperliquid.HyperliquidError('down')):
            with self.assertRaises(products.UpstreamUnavailable):
                products.futuros_markets()

    def test_crypto(self):
        from agent_api import products

        token = SimpleNamespace(symbol='BTCB', ticker='BTC', name='Bitcoin', category='crypto', address='0x1',
                                decimals=18, max_order_usd=500)
        with mock.patch('cusd_plus.crypto_prices.market_rows',
                        return_value=[{'token': token, 'price_usd': None, 'day_change_pct': None,
                                       'priced_at': None}]):
            row = products.crypto_markets()['markets'][0]
            prices = products.prices('crypto', {'btc'})
        self.assertEqual((row['price_usd'], row['max_order_usd']), (None, '500'))
        self.assertEqual(prices['prices'], [{'symbol': 'BTCB', 'ticker': 'BTC', 'price_usd': None, 'priced_at': None}])

    def test_stocks(self):
        from agent_api import products

        item = {'primaryMarket': {'symbol': 'NVDAon', 'price': 181.25, 'priceChangePct24h': -0.5},
                'underlyingMarket': {'ticker': 'NVDA', 'name': 'NVIDIA', 'marketCap': 1}}
        with mock.patch('cusd_plus.gm_api.all_market', return_value=[item]), \
                mock.patch('cusd_plus.gm_api.market_status', return_value={}), \
                mock.patch('cusd_plus.gm_api.session_from_status', return_value='regular'):
            data = products.stock_markets()
        self.assertEqual(data['session'], 'regular')
        self.assertEqual(data['markets'][0]['price_usd'], '181.25')
        with mock.patch('cusd_plus.gm_api.all_market', side_effect=RuntimeError('down')):
            with self.assertRaises(products.UpstreamUnavailable):
                products.stock_markets()
        odd = {**item, 'underlyingMarket': {**item['underlyingMarket'], 'marketCap': 'n/a'}}
        with mock.patch('cusd_plus.gm_api.all_market', return_value=[odd]), \
                mock.patch('cusd_plus.gm_api.market_status', return_value={}), \
                mock.patch('cusd_plus.gm_api.session_from_status', return_value='regular'):
            self.assertEqual(len(products.stock_markets()['markets']), 1)

    def test_a_lease_taken_over_before_release_is_not_deleted(self):
        from agent_api import products

        cache.clear()

        def slow():
            cache.set('agent-api-markets:stocks:rebuilding', 'someone-else', 60)  # ours lapsed, retaken
            return {'product': 'stocks', 'markets': []}

        with mock.patch.dict('agent_api.products._BUILDERS', {'stocks': slow}):
            products._cached_builder('stocks')()
        self.assertEqual(cache.get('agent-api-markets:stocks:rebuilding'), 'someone-else')
        cache.clear()

    def test_a_typed_sort_is_ignored(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory

        from agent_api.admin import AgentApiRequestAdmin

        boss = get_user_model().objects.create_superuser(username='boss5', password='x', firebase_uid='boss5')
        request = RequestFactory().get('/', {'o': '-5'})
        request.user = boss
        from agent_api.admin import AgentApiKeyAdmin, AgentApiKeyEventAdmin

        for cls, model in ((AgentApiRequestAdmin, AgentApiRequest), (AgentApiKeyEventAdmin, AgentApiKeyEvent),
                           (AgentApiKeyAdmin, AgentApiKey)):
            request = RequestFactory().get('/', {'o': '-3'})
            request.user = boss
            with mock.patch('django.contrib.admin.ModelAdmin.changelist_view', return_value='ok') as view:
                cls(model, AdminSite()).changelist_view(request)
            self.assertNotIn('o', view.call_args.args[0].GET, cls.__name__)

    def test_an_over_limit_spend_with_a_vanished_counter_is_no_500(self):
        with mock.patch('django.core.cache.cache.decr', side_effect=ValueError):
            self.assertTrue(keys.spend_budget('t-gone', 10, 10))
            self.assertFalse(keys.spend_budget('t-gone', 5, 10))

    def test_a_refused_global_budget_gives_the_owner_share_back(self):
        self.assertTrue(keys.spend_budget('t-global', 10, 10))  # the global one is used up
        self.assertFalse(keys.spend_budgets(('t-owner', 100), ('t-global', 10), cost=5))
        self.assertTrue(keys.spend_budget('t-owner', 100, 100))  # nothing kept from the refused spend

    def test_too_many_query_fields_is_a_bad_request(self):
        from django.core.exceptions import TooManyFieldsSent

        from agent_api.views import exception_handler

        response = exception_handler(TooManyFieldsSent('x'), {'request': SimpleNamespace(_request=SimpleNamespace())})
        self.assertEqual(response.status_code, 400)

    def test_admin_lists_never_facet_or_sort_by_unindexed_columns(self):
        from django.contrib import admin as django_admin

        from agent_api.admin import AgentApiKeyAdmin, AgentApiKeyEventAdmin, AgentApiRequestAdmin

        for cls in (AgentApiKeyAdmin, AgentApiKeyEventAdmin, AgentApiRequestAdmin):
            self.assertEqual(cls.show_facets, django_admin.ShowFacets.NEVER)
        self.assertEqual((AgentApiRequestAdmin.sortable_by, AgentApiKeyEventAdmin.sortable_by), (('id',), ('id',)))

    def test_others_get_the_last_good_copy_while_one_rebuilds(self):
        from agent_api import products

        cache.clear()
        with mock.patch.dict('agent_api.products._BUILDERS', {'stocks': lambda: {'product': 'stocks', 'markets': [1]}}):
            first = products._cached_builder('stocks')()
        cache.delete('agent-api-markets:stocks')  # expired
        cache.add('agent-api-markets:stocks:rebuilding', 'someone', 60)  # someone is rebuilding
        self.assertEqual(products._cached_builder('stocks')(), first)
        self.assertIn('built_at', first)
        cache.clear()

    def test_a_503_says_when_to_retry(self):
        from agent_api.views import ApiError, exception_handler

        response = exception_handler(ApiError('upstream_unavailable', 503),
                                     {'request': SimpleNamespace(_request=SimpleNamespace())})
        self.assertEqual(response['Retry-After'], '5')
        self.assertIn('segundos', response.data['error']['message'])

    def test_market_rebuilds_are_single_flight_and_charged(self):
        from agent_api import keys as agent_keys
        from agent_api import products

        cache.clear()
        cache.add('agent-api-markets:stocks:rebuilding', 1, 10)
        with self.assertRaises(products.UpstreamUnavailable):
            products._cached_builder('stocks')()  # another worker is rebuilding
        cache.clear()
        market = SimpleNamespace(dex='xyz')
        with mock.patch('cusd_plus.perps_catalog.markets', return_value=[market]), \
                mock.patch('agent_api.products.FUTUROS_WEIGHT_PER_MINUTE', 30), \
                mock.patch.dict('agent_api.products._BUILDERS',
                                {'futuros': lambda: {'product': 'futuros', 'markets': [{'mark_px': '1'}]}}):
            self.assertTrue(agent_keys.spend_budget('agent-api-futuros-weight', 15, 30))
            with self.assertRaises(products.UpstreamUnavailable):
                products._cached_builder('futuros')()  # 15 + 20 > 30: not read
        cache.clear()

    def test_a_futuros_rebuild_reads_only_the_dexes_the_budget_pays_for(self):
        from agent_api import products

        cache.clear()
        markets = [SimpleNamespace(dex=''), SimpleNamespace(dex='a'), SimpleNamespace(dex='b')]
        cache.set('perps_ctx:core', {}, 60)  # free
        seen = []

        def build(dexes=None):
            seen.append(dexes)
            return {'product': 'futuros', 'markets': [{'mark_px': None}], 'partial': True}

        with mock.patch('cusd_plus.perps_catalog.markets', return_value=markets), \
                mock.patch('agent_api.products.FUTUROS_WEIGHT_PER_MINUTE', 20), \
                mock.patch.dict('agent_api.products._BUILDERS', {'futuros': build}):
            products._cached_builder('futuros')()
        self.assertEqual(seen, [{'', 'a'}])  # core cached, one paid dex, the other left out
        cache.clear()

    def test_a_rebuild_that_was_already_done_is_not_repeated(self):
        from agent_api import products

        cache.clear()
        calls = []

        def build():
            calls.append(1)
            return {'product': 'stocks', 'markets': []}

        real_lock = __import__('cusd_plus.schema', fromlist=['x'])._acquire_gm_quote_lock

        def lock_then_filled(c, key, timeout=30):
            release = real_lock(c, key, timeout)
            c.set('agent-api-markets:stocks', {'product': 'stocks', 'markets': ['done']}, 10)  # another finished
            return release

        with mock.patch('cusd_plus.schema._acquire_gm_quote_lock', side_effect=lock_then_filled), \
                mock.patch.dict('agent_api.products._BUILDERS', {'stocks': build}):
            self.assertEqual(products._cached_builder('stocks')()['markets'], ['done'])
        self.assertEqual(calls, [])
        cache.clear()

    def test_a_failure_seen_after_the_lease_is_not_retried(self):
        from agent_api import products

        cache.clear()
        calls = []
        real_lock = __import__('cusd_plus.schema', fromlist=['x'])._acquire_gm_quote_lock

        def lock_then_failed(c, key, timeout=30):
            release = real_lock(c, key, timeout)
            c.set('agent-api-markets:stocks', 'down', 5)  # another request just failed
            return release

        with mock.patch('cusd_plus.schema._acquire_gm_quote_lock', side_effect=lock_then_failed), \
                mock.patch.dict('agent_api.products._BUILDERS', {'stocks': lambda: calls.append(1)}):
            with self.assertRaises(products.UpstreamUnavailable):
                products._cached_builder('stocks')()
        self.assertEqual(calls, [])
        self.assertIsNone(cache.get('agent-api-markets:stocks:rebuilding'))  # released
        cache.clear()

    def test_a_failed_market_is_remembered_briefly(self):
        from agent_api import products

        cache.clear()
        calls = []

        def down():
            calls.append(1)
            raise products.UpstreamUnavailable('futuros')

        with mock.patch.dict('agent_api.products._BUILDERS', {'futuros': down}):
            build = products._cached_builder('futuros')
            for _ in range(3):
                with self.assertRaises(products.UpstreamUnavailable):
                    build()
        self.assertEqual(len(calls), 1)
        cache.clear()
