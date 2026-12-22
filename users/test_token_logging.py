"""Tokens, decoded token contents and device codes stay out of the logs."""
import ast
import io
import json
import logging
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from graphene_django.views import GraphQLView
from graphql_jwt.utils import jwt_decode, jwt_encode

from config.log_redaction import _redact
from config.urls import LoggingGraphQLView
from notifications.fcm_service import register_device_token, send_user_push
from notifications.models import Notification
from security.schema import RequestDeviceTrust
from users.jwt import refresh_token_payload_handler
from users.schema import RefreshToken
from users.web3auth_schema import Web3AuthLoginMutation

USERNAME = 'private-username-canary'


class TokenLoggingTest(SimpleTestCase):
    def setUp(self):
        self.user = get_user_model()(id=987654, username=USERNAME, auth_token_version=3, is_active=True)
        self.refresh = jwt_encode(refresh_token_payload_handler(self.user))

    def _refresh(self, token, **overrides):
        """Run the mutation; returns (result or None, everything logged or printed)."""
        stdout = io.StringIO()
        result = None
        manager = SimpleNamespace(get=lambda **kwargs: self.user)
        model = SimpleNamespace(objects=manager, DoesNotExist=get_user_model().DoesNotExist)
        with self.assertLogs(level=logging.DEBUG) as logs, redirect_stdout(stdout), \
                patch('users.schema.get_user_model', return_value=model):
            try:
                result = RefreshToken.mutate(None, SimpleNamespace(context=None), token, **overrides)
            except Exception:  # the mutation re-raises; only its logging matters here
                pass
        return result, '\n'.join(logs.output) + stdout.getvalue()

    def _assert_clean(self, output, *tokens):
        for token in tokens:
            for part in token.split('.'):
                self.assertNotIn(part, output)
        for private in (USERNAME, 'origIat', "'exp'"):
            self.assertNotIn(private, output)

    def test_refresh_never_logs_a_token_or_its_payload(self):
        result, output = self._refresh(self.refresh)
        self.assertEqual(jwt_decode(result.token)['user_id'], self.user.id)
        self._assert_clean(output, self.refresh, result.token)
        # The non-sensitive diagnostics stay.
        self.assertIn('RefreshToken mutation called', output)
        self.assertIn(str(self.user.id), output)

    def test_token_sent_in_another_argument_is_not_logged(self):
        _, output = self._refresh(self.refresh, account_type=self.refresh, business_id=self.refresh)
        self._assert_clean(output, self.refresh)

    def test_a_jwt_is_removed_from_any_log_line(self):
        with self.assertLogs('any.logger', level=logging.INFO) as logs:
            log = logging.getLogger('any.logger')
            log.info('as argument %s end', self.refresh)
            log.info(f'in text {self.refresh} end')
            log.info('in a dict %s', {'business_id': self.refresh})
            log.info('untouched %s', 'value')
            log.info('prefixed %s', f'eyJ12345678.abcdefgh.{self.refresh}')
            try:
                raise ValueError(self.refresh)
            except ValueError:
                log.exception('failed')
        self._assert_clean('\n'.join(logs.output), self.refresh)
        self.assertEqual(logs.records[0].getMessage(), 'as argument [jwt] end')
        self.assertEqual(logs.records[3].getMessage(), 'untouched value')
        self.assertIn('ValueError: [jwt]', logs.output[5])

    def test_redaction_time_is_linear(self):
        for hostile in ('eyJ' * 300000, 'eyJ.' * 200000, 'eyJ-' * 200000, '.' * 800000):
            started = time.monotonic()
            _redact(hostile)
            self.assertLess(time.monotonic() - started, 2)

    def test_rejected_refresh_never_logs_the_token(self):
        self.user.auth_token_version = 4  # revoked since the token was issued
        result, output = self._refresh(self.refresh)
        self.assertIsNone(result)
        self._assert_clean(output, self.refresh)
        self.assertIn('Token version mismatch', output)

    def test_malformed_refresh_never_logs_the_token(self):
        token = self.refresh[:-8] + 'tampered'
        result, output = self._refresh(token)
        self.assertIsNone(result)
        self._assert_clean(output, token)
        self.assertIn('RefreshToken error', output)

    def test_device_trust_code_is_never_logged(self):
        user = SimpleNamespace(id=1, is_authenticated=True, email='canary@example.com',
                               phone_number='5550001234', phone_country='VE')
        info = SimpleNamespace(context=SimpleNamespace(user=user))
        for method in ('email', 'sms'):
            with self.subTest(method=method), patch('security.schema.cache') as cache, \
                    patch('secrets.randbelow', return_value=7), \
                    self.assertLogs('security.schema', level=logging.DEBUG) as logs:
                cache.get.return_value = None
                self.assertTrue(RequestDeviceTrust.mutate(None, info, {}, method).success)
            output = '\n'.join(logs.output)
            for private in ('777777', user.email, user.phone_number):
                self.assertNotIn(private, output)

    def test_login_errors_never_quote_the_token_or_database_values(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, headers={}))
        private = 'canary-token-or-email'
        with patch('firebase_admin.auth.verify_id_token', side_effect=ValueError(private)), \
                self.assertLogs('users.web3auth_schema', level=logging.DEBUG) as logs:
            self.assertFalse(Web3AuthLoginMutation.mutate(None, info, firebase_id_token=private).success)
        self.assertNotIn(private, '\n'.join(logs.output))
        self.assertIn('ValueError', '\n'.join(logs.output))

        # An error past token verification reaches the outer handler.
        with patch('firebase_admin.auth.verify_id_token') as verify, \
                self.assertLogs('users.web3auth_schema', level=logging.DEBUG) as logs:
            verify.return_value.get.side_effect = RuntimeError(private)
            self.assertFalse(Web3AuthLoginMutation.mutate(None, info, firebase_id_token=private).success)
        self.assertNotIn(private, '\n'.join(logs.output))
        self.assertIn('Web3Auth login error: RuntimeError', '\n'.join(logs.output))

    def test_log_calls_do_not_interpolate_whole_tokens_or_payloads(self):
        """Covers the flows too long to run here (account switch, business opt-in)."""
        secret = {'refreshToken', 'refresh_token', 'token', 'new_token', 'access_token', 'new_access_token',
                  'token_str', 'token_data', 'batch_tokens', 'payload', 'new_payload', 'refresh_payload',
                  'jwt_claims', 'jwt_context', 'firebase_id_token', 'decoded_token'}

        def exposed(node):
            if isinstance(node, ast.Name):
                return node.id in secret
            if isinstance(node, ast.Call) and (getattr(node.func, 'id', '') == 'len'
                                               or getattr(node.func, 'attr', '') == 'get'):
                return False  # a count, or one named field such as jwt_claims.get('account_type')
            return any(exposed(child) for child in ast.iter_child_nodes(node))

        for name in ('users/schema.py', 'users/jwt.py', 'users/web3auth_schema.py',
                     'notifications/fcm_service.py', 'security/schema.py', 'blockchain/mutations.py'):
            tree = ast.parse((Path(settings.BASE_DIR) / name).read_text())
            for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
                func = call.func
                is_log = getattr(func, 'id', '') == 'print' or (
                    isinstance(func, ast.Attribute) and getattr(func.value, 'id', '') == 'logger')
                if is_log:
                    self.assertFalse(any(exposed(arg) for arg in [*call.args, *call.keywords]), f'{name}:{call.lineno}')

    @override_settings(DEBUG=True)
    def test_debug_request_log_redacts_token_operations(self):
        for operation in ('refreshToken(refreshToken: $t) { token }',
                          'web3AuthLogin(firebaseIdToken: $t) { success }',
                          'registerFcmToken(token: $t) { success }'):
            request = RequestFactory().post(
                '/graphql/', json.dumps({'query': f'mutation M($t: String!) {{ {operation} }}',
                                         'variables': {'t': 'canary-token'}}), content_type='application/json')
            request.user = SimpleNamespace(is_authenticated=False)
            with self.subTest(operation=operation), self.assertLogs(level=logging.DEBUG) as logs, \
                    patch.object(GraphQLView, 'dispatch', return_value=HttpResponse()):
                LoggingGraphQLView.as_view()(request)
            output = '\n'.join(logs.output)
            self.assertNotIn('canary-token', output)
            self.assertIn('GraphQL Variables: [redacted]', output)

    @override_settings(DEBUG=True)
    def test_debug_request_log_has_variable_names_not_values(self):
        for body in ({'query': 'mutation X($a: String) { other(a: $a) }', 'variables': {'a': 'canary-token'}},
                     {'variables': {'a': 'canary-token'}}, {'query': '{ me }', 'variables': 'canary-token'},
                     {'query': 'mutation { registerFCMToken(token: "canary-token") { ok } }'},
                     {'query': 'mutation { x(a: "q\\" canary-token", b: """canary-token""") { ok } }'},
                     {'query': 'mutation { x(a: "canary-token'}, {'query': 'mutation { x(a: """canary-token'}):
            request = RequestFactory().post('/graphql/', json.dumps(body), content_type='application/json')
            request.user = SimpleNamespace(is_authenticated=False)
            with self.subTest(body=body), self.assertLogs(level=logging.DEBUG) as logs, \
                    patch.object(GraphQLView, 'dispatch', return_value=HttpResponse()):
                LoggingGraphQLView.as_view()(request)
            self.assertNotIn('canary-token', '\n'.join(logs.output))
            self.assertIn('GraphQL Query: ', '\n'.join(logs.output))


class PushTokenLoggingTest(TestCase):
    def test_push_tokens_are_never_logged(self):
        token = 'fcm-canary-0123456789abcdef'
        user = get_user_model().objects.create_user(username='push-log', firebase_uid='push-log')
        with self.assertLogs(level=logging.DEBUG) as logs, \
                patch('notifications.fcm_service.send_batch_notifications', return_value={}) as send:
            register_device_token(user, token, 'android', 'device-1')
            register_device_token(user, 'same-as-device', 'android', 'same-as-device')
            notification = Notification.objects.create(
                user=user, notification_type='SYSTEM', title='t', message='m')
            send_user_push(notification)
        self.assertEqual({pair[0] for pair in send.call_args.kwargs['tokens']}, {token, 'same-as-device'})
        output = '\n'.join(logs.output)
        self.assertNotIn(token, output)
        self.assertNotIn(token[-10:], output)
        self.assertNotIn('same-as-device', output)
