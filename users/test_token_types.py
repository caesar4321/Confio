"""A refresh token never authenticates a request; an access token never renews itself."""
import json
import logging
from types import SimpleNamespace
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.http import JsonResponse
from django.test import RequestFactory, TestCase, override_settings
from graphql_jwt.exceptions import PermissionDenied
from graphql_jwt.utils import jwt_decode, jwt_encode

from blockchain.mutations import CheckBusinessOptInMutation
from config.schema import schema
from config.views import guardarian_transaction_proxy
from p2p_exchange.middleware import JWTAuthMiddleware
from p2p_exchange.subscription_consumer import GraphQLSubscriptionConsumer
from smart_account.context import jwt_account_type
from users.jwt import jwt_payload_handler, refresh_token_payload_handler, verify_auth_token_version
from users.jwt_context import get_jwt_business_context_with_validation
from users.middleware import AuthTokenVersionMiddleware
from users.schema import SwitchAccountToken

REFRESH = '''mutation RefreshToken($t: String!) { refreshToken(refreshToken: $t) { token } }'''


class TokenTypeTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='token-type', firebase_uid='token-type')
        self.access = jwt_encode(jwt_payload_handler(self.user))
        self.refresh = jwt_encode(refresh_token_payload_handler(self.user))
        untyped = jwt_payload_handler(self.user)
        del untyped['type']
        self.untyped = jwt_encode(untyped)
        # Everything that must not authenticate a request.
        self.refused = {'refresh': self.refresh, 'untyped': self.untyped}

    def request(self, token):
        request = RequestFactory().post(
            '/graphql/', json.dumps({'operationName': 'Me', 'query': '{ me { id } }'}),
            content_type='application/json', HTTP_AUTHORIZATION=f'JWT {token}')
        request.user = AnonymousUser()
        return request

    def each_refused(self):
        for name, token in self.refused.items():
            with self.subTest(token=name):
                yield token

    def test_http_middleware(self):
        def user_for(token):
            request = self.request(token)
            AuthTokenVersionMiddleware(lambda _request: JsonResponse({}))(request)
            return request.user

        self.assertEqual(user_for(self.access), self.user)
        for token in self.each_refused():
            self.assertFalse(user_for(token).is_authenticated)

    def test_version_check(self):
        self.assertEqual(verify_auth_token_version(self.access)['user_id'], self.user.id)
        for token in self.each_refused():
            with self.assertRaisesMessage(PermissionDenied, 'Invalid payload'):
                verify_auth_token_version(token)

    def test_graphql(self):
        from graphql_jwt.middleware import JSONWebTokenMiddleware

        def run(token):
            return schema.execute('{ me { id } }', context_value=self.request(token),
                                  middleware=[JSONWebTokenMiddleware()])

        result = run(self.access)
        self.assertIsNone(result.errors)
        self.assertEqual(result.data['me']['id'], str(self.user.id))
        for token in self.each_refused():
            # Every released app answers this message by renewing its access token.
            self.assertEqual([error.message for error in run(token).errors], ['Invalid payload'])

    def test_account_context(self):
        def read(token):
            request = self.request(token)
            request.user = self.user  # even when something else authenticated the request
            context = get_jwt_business_context_with_validation(SimpleNamespace(context=request))
            return context and context['account_type'], jwt_account_type(request)

        self.assertEqual(read(self.access), ('personal', 'personal'))
        for token in self.each_refused():
            self.assertEqual(read(token), (None, None))

    def test_business_opt_in_fallback(self):
        def claims_read(token):
            request = self.request(token)
            request.user = self.user
            with patch('blockchain.algorand_account_manager.algorand_onboarding_enabled', return_value=True), \
                    patch('users.jwt_context.get_jwt_business_context_with_validation', return_value=None), \
                    self.assertLogs('blockchain.mutations', level=logging.INFO) as logs:
                CheckBusinessOptInMutation.mutate(None, SimpleNamespace(context=request))
            return 'CheckBusinessOptIn: account_type=personal' in '\n'.join(logs.output)

        self.assertTrue(claims_read(self.access))
        for token in self.each_refused():
            self.assertFalse(claims_read(token))

    def test_websockets(self):
        def connect(token):
            async def app(scope, receive, send):
                return scope['user'], scope['account_context']
            with patch('django.db.close_old_connections'), patch('channels.db.close_old_connections'):
                return async_to_sync(JWTAuthMiddleware(app))(
                    {'type': 'websocket', 'query_string': f'token={token}'.encode()}, None, None)

        user, context = connect(self.access)
        self.assertEqual(user, self.user)
        self.assertEqual(context['account_type'], 'personal')
        for token in self.each_refused():
            user, context = connect(token)
            self.assertFalse(user.is_authenticated)
            self.assertIsNone(context)

    def test_websocket_subscriptions(self):
        def user_for(token):
            with patch('channels.db.close_old_connections'):
                return async_to_sync(GraphQLSubscriptionConsumer().authenticate_token)(token)

        self.assertEqual(user_for(self.access), self.user)
        for token in self.each_refused():
            self.assertIsNone(user_for(token))

    @override_settings(GUARDARIAN_API_KEY='k')
    def test_guardarian_proxy(self):
        def status(token):
            with patch('security.integrity_service.app_check_service.verify_request_header',
                       return_value={'success': True}), \
                    patch('security.face_client.request_update_required', return_value=True):
                return guardarian_transaction_proxy(self.request(token)).status_code

        self.assertEqual(status(self.access), 426)  # past authentication, stopped at the next check
        for token in self.each_refused():
            self.assertEqual(status(token), 401)

    def renew(self, token):
        return schema.execute(REFRESH, variable_values={'t': token}, context_value=self.request(token))

    def test_refresh_mutation(self):
        result = self.renew(self.refresh)
        self.assertIsNone(result.errors)
        renewed = result.data['refreshToken']['token']
        self.assertEqual(jwt_decode(renewed)['type'], 'access')
        self.assertEqual(verify_auth_token_version(renewed)['user_id'], self.user.id)
        for name, token in (('access', self.access), ('renewed', renewed), ('untyped', self.untyped)):
            with self.subTest(token=name):
                # The app signs in again on exactly this message.
                self.assertEqual([error.message for error in self.renew(token).errors], ['Invalid refresh token'])

    def test_switched_account_token_is_an_access_token(self):
        from users.models import Account
        Account.objects.get_or_create(user=self.user, account_type='personal', account_index=0)
        request = self.request(self.access)
        request.user = self.user
        token = SwitchAccountToken.mutate(None, SimpleNamespace(context=request), 'personal', 0).token
        self.assertEqual(verify_auth_token_version(token)['account_type'], 'personal')
        self.assertEqual([error.message for error in self.renew(token).errors], ['Invalid refresh token'])

    def test_a_refusal_logs_the_user_id_and_nothing_else(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            with self.assertRaises(PermissionDenied):
                verify_auth_token_version(self.refresh)
            self.renew(self.access)
        output = '\n'.join(logs.output)
        self.assertIn(f'Refused a token that is not of type access: user={self.user.id}', output)
        self.assertIn(f'Refused a token that is not of type refresh: user={self.user.id}', output)
        for token in (self.refresh, self.access):
            for part in token.split('.'):
                self.assertNotIn(part, output)
        self.assertNotIn(self.user.username, output)
