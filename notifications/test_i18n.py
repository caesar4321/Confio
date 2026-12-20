"""pt-BR for server-written copy: push texts per phone language, legal documents, the assistant's first words."""
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from notifications import i18n
from notifications.models import FCMDeviceToken

CATALOG = (
    {'Pago recibido': 'Pagamento recebido', 'Pendiente': 'Pendente'},
    [],
)


def _with_catalog(exact, patterns=()):
    compiled = []
    for source, target in patterns:
        import re
        slots = [int(n) for n in re.findall(r'\{(\d+)\}', source)]
        body = ''.join('(.+?)' if re.fullmatch(r'\{\d+\}', p) else re.escape(p) for p in re.split(r'(\{\d+\})', source))
        compiled.append((re.compile(f'^{body}$'), target, slots))
    return mock.patch.object(i18n, '_catalog', return_value=(exact, compiled))


class TranslateTests(SimpleTestCase):
    def test_language_tags(self):
        for raw, expected in (('pt', 'pt'), ('pt-BR', 'pt'), ('PT_br', 'pt'), ('es', 'es'), ('', 'es'), (None, 'es'),
                              ('ptx', 'es'), ('en', 'es')):
            self.assertEqual(i18n.normalize_language(raw), expected, raw)

    def test_request_language_is_blank_when_the_app_did_not_say(self):
        self.assertEqual(i18n.request_language({}), '')
        self.assertEqual(i18n.request_language(None), '')
        self.assertEqual(i18n.request_language({'HTTP_X_CONFIO_LANGUAGE': 'pt'}), 'pt')
        self.assertEqual(i18n.request_language({'HTTP_X_CONFIO_LANGUAGE': 'es'}), 'es')

    def test_spanish_is_left_as_written(self):
        with _with_catalog({'Pago recibido': 'Pagamento recebido'}):
            self.assertEqual(i18n.translate('Pago recibido', 'es'), 'Pago recibido')
            self.assertEqual(i18n.translate('Pago recibido', ''), 'Pago recibido')

    def test_exact_and_pattern_with_values(self):
        with _with_catalog({'Pago recibido': 'Pagamento recebido', 'Pendiente': 'Pendente'},
                           [('Recibiste {0} de {1}', 'Você recebeu {0} de {1}'), ('Estado: {0}', 'Status: {0}')]):
            self.assertEqual(i18n.translate(' Pago  recibido', 'pt'), ' Pagamento recebido')
            self.assertEqual(i18n.translate('Recibiste $5 de Ana', 'pt'), 'Você recebeu $5 de Ana')
            # Values go out as they are, even one that equals catalog text.
            self.assertEqual(i18n.translate('Estado: Pendiente', 'pt'), 'Status: Pendiente')
            self.assertEqual(i18n.translate('Texto nuevo', 'pt'), 'Texto nuevo')

    def test_shipped_catalog_loads_and_keeps_values(self):
        i18n._catalog.cache_clear()
        exact, patterns = i18n._catalog()
        self.assertTrue(exact)
        self.assertTrue(patterns)


class PushLanguageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username='i18n_push_user', firebase_uid='i18n-push-uid')

    def test_registration_keeps_the_app_language(self):
        from notifications.fcm_service import register_device_token
        token = register_device_token(self.user, 'tok-pt', 'android', 'dev-1', language='pt')
        self.assertEqual(token.language, 'pt')
        older = register_device_token(self.user, 'tok-old', 'ios', 'dev-2')
        self.assertEqual(older.language, '')

    def test_each_phone_gets_its_language(self):
        from notifications import fcm_service
        es = FCMDeviceToken.objects.create(user=self.user, token='tok-es', device_type='ios', language='es')
        pt = FCMDeviceToken.objects.create(user=self.user, token='tok-pt', device_type='android', language='pt')
        old = FCMDeviceToken.objects.create(user=self.user, token='tok-old', device_type='android')
        sent = []

        def fake(tokens, title, body, *args, **kwargs):
            sent.append((sorted(t[0] for t in tokens), title, body))
            return {'success': True, 'sent': len(tokens), 'failed': 0, 'errors': [], 'invalid_tokens': []}

        with _with_catalog({'Pago recibido': 'Pagamento recebido', 'Pendiente': 'Pendente'}), \
                mock.patch.object(fcm_service, '_send_batch_notifications_in_language', side_effect=fake):
            result = fcm_service.send_batch_notifications(
                [('tok-es', es.id), ('tok-pt', pt.id), ('tok-old', old.id)], 'Pago recibido', 'Pendiente', {})
        self.assertEqual(sorted(sent), [
            (['tok-es', 'tok-old'], 'Pago recibido', 'Pendiente'),
            (['tok-pt'], 'Pagamento recebido', 'Pendente'),
        ])
        self.assertEqual(result['sent'], 3)
        self.assertTrue(result['success'])

    def test_community_and_messages_pushes_go_out_as_written(self):
        from notifications import fcm_service
        pt = FCMDeviceToken.objects.create(user=self.user, token='tok-pt', device_type='android', language='pt')
        for channel in ('community', 'messages'):
            with _with_catalog({'Pago recibido': 'Pagamento recebido'}), \
                    mock.patch.object(fcm_service, '_send_batch_notifications_in_language',
                                      return_value={'success': True, 'sent': 1}) as inner:
                fcm_service.send_batch_notifications([('tok-pt', pt.id)], 'Pago recibido', 'Pago recibido', {},
                                                     channel_id=channel)
            self.assertEqual(inner.call_args.args[1:3], ('Pago recibido', 'Pago recibido'), channel)

    def test_all_spanish_sends_once_unchanged(self):
        from notifications import fcm_service
        es = FCMDeviceToken.objects.create(user=self.user, token='tok-es', device_type='ios', language='es')
        with mock.patch.object(fcm_service, '_send_batch_notifications_in_language',
                               return_value={'success': True, 'sent': 1}) as inner:
            fcm_service.send_batch_notifications([('tok-es', es.id)], 'Pago recibido', 'x', {})
        inner.assert_called_once()
        self.assertEqual(inner.call_args.args[1], 'Pago recibido')


class LegalTranslationTests(SimpleTestCase):
    def test_portuguese_documents_are_complete_for_the_live_versions(self):
        from users.legal.documents import DELETION, PRIVACY, TERMS
        from users.legal.translations import localized
        for doc_type, document in (('terms', TERMS), ('privacy', PRIVACY), ('deletion', DELETION)):
            translated, served = localized(document, doc_type, 'pt')
            self.assertEqual(served, 'pt', doc_type)
            self.assertEqual(translated['version'], document['version'])
            self.assertFalse(translated['is_legally_binding'])
            self.assertEqual(translated['sections'][0]['title'], 'Sobre esta tradução')
            self.assertEqual(len(translated['sections']), len(document['sections']) + 1)
            self.assertNotEqual(translated['title'], document['title'])
            # Content dicts' keys are shown as headings: none stays a Spanish/English identifier.
            import json
            shown = json.dumps(translated, ensure_ascii=False)
            for identifier in ('personal_info', 'payments_and_ramps', 'ahorro_con_rendimiento'):
                self.assertNotIn(f'"{identifier}"', shown)

    def test_two_headings_with_one_label_serve_spanish(self):
        from users.legal import translations
        document = {'version': '9', 'title': 'T', 'sections': [{'title': 'S', 'content': {'a': 'x', 'b': 'y'}}]}
        catalog = {'source_versions': {'terms': '9'}, 'key_labels': {'a': 'mesmo', 'b': 'mesmo'},
                   'terms': {'T': 'T-pt', 'S': 'S-pt', 'x': 'x-pt', 'y': 'y-pt'}}
        with mock.patch.object(translations, '_catalog', return_value=catalog):
            served, language = translations.localized(document, 'terms', 'pt')
        self.assertEqual(language, 'es')
        self.assertEqual(served, document)

    def test_spanish_when_asked_or_when_the_version_moved(self):
        from users.legal.documents import TERMS
        from users.legal.translations import localized
        self.assertEqual(localized(TERMS, 'terms', 'es'), (TERMS, 'es'))
        self.assertEqual(localized(TERMS, 'terms', None), (TERMS, 'es'))
        newer = {**TERMS, 'version': '99.0.0'}
        self.assertEqual(localized(newer, 'terms', 'pt'), (newer, 'es'))

    def test_spanish_when_a_string_is_untranslated(self):
        from users.legal.documents import TERMS
        from users.legal.translations import localized
        changed = {**TERMS, 'sections': [*TERMS['sections'], {'title': 'Nueva sección', 'content': 'Texto nuevo'}]}
        self.assertEqual(localized(changed, 'terms', 'pt'), (changed, 'es'))


class AssistantLanguageTests(SimpleTestCase):
    def _viewer(self, language):
        meta = {'HTTP_X_CONFIO_LANGUAGE': language} if language else {}
        return SimpleNamespace(request_meta=meta, user=None)

    def test_before_writing_the_app_language_decides(self):
        from assistant import suggestions
        with mock.patch.object(suggestions, '_own_messages', return_value=[]):
            self.assertEqual(suggestions.person_language(self._viewer('pt'), 'AR'), 'pt')
            self.assertEqual(suggestions.person_language(self._viewer('es'), 'BR'), 'es')
            # Builds that do not send the header: Brazil means Portuguese, as before.
            self.assertEqual(suggestions.person_language(self._viewer(''), 'BR'), 'pt')
            self.assertEqual(suggestions.person_language(self._viewer(''), 'AR'), 'es')

    def test_language_note_follows_the_app_until_the_person_writes_spanish(self):
        from assistant.engine import language_note

        def belt(app, message):
            from assistant.engine import resolved_language
            viewer = self._viewer(app)
            return SimpleNamespace(viewer=viewer, last_user_message=message,
                                   language=lambda: resolved_language(viewer, message))

        from assistant import suggestions
        history = mock.patch.object(suggestions, '_own_messages', return_value=[])
        history.start()
        self.addCleanup(history.stop)
        self.assertIn('contesta todo en portugués', language_note(belt('pt', '')))
        self.assertIn('contesta todo en portugués', language_note(belt('pt', 'ok')))
        self.assertEqual(language_note(belt('pt', 'hola, quiero enviar dinero a mi mamá')), '')
        self.assertEqual(language_note(belt('es', '')), '')
        self.assertEqual(language_note(belt('', '')), '')

    def test_an_ambiguous_reply_keeps_a_spanish_conversation_in_spanish(self):
        from assistant import suggestions
        from assistant.engine import resolved_language
        viewer = self._viewer('pt')
        with mock.patch.object(suggestions, '_own_messages', return_value=['quiero enviar dinero a mi mamá']):
            self.assertEqual(resolved_language(viewer, 'ok'), 'es')
            self.assertEqual(resolved_language(viewer, '100'), 'es')
        with mock.patch.object(suggestions, '_own_messages', return_value=[]):
            self.assertEqual(resolved_language(viewer, 'ok'), 'pt')
