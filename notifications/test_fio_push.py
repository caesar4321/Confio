import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.http import Http404
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve
from django.utils import timezone

from . import fcm_service as fcm
from .fio_push import FACES, FACE_ROOT, presentation


class FioPushTests(SimpleTestCase):
    def messages(self, kind, **metadata):
        notice = SimpleNamespace(notification_type=kind, data=metadata, id=1, created_at=timezone.now(),
                                 business=None, account=None, related_object_id=None, related_object_type=None,
                                 action_url=None, is_broadcast=False, save=Mock())
        payload = fcm.prepare_push_data(notice)
        with patch.object(fcm.FCMDeviceToken.objects, 'filter') as query, patch.object(fcm.messaging, 'send_each') as send:
            query.return_value.values_list.return_value = [(1, 'es'), (2, 'pt')]
            send.return_value = SimpleNamespace(success_count=1, failure_count=0, responses=[SimpleNamespace(success=True)])
            result = fcm.send_batch_notifications([('one', 1), ('two', 2)], 'Original', 'Texto', payload, 4, notice)
            self.assertEqual(result['sent'], 2)
            self.assertNotIn('fio_face', payload)
            return [json.loads(str(call.args[0][0])) for call in send.call_args_list]

    def test_localized_alerts(self):
        es, pt = self.messages('SYSTEM', type='whatsapp_link', fio_event='discount')
        self.assertIn('descuento', es['notification']['title'])
        self.assertIn('desconto', pt['notification']['title'])
        for msg in (es, pt):
            self.assertEqual(msg['android']['notification']['image'], FACE_ROOT + 'happy.png')
            self.assertEqual(msg['data']['fio_face'], 'happy')
            aps = msg['apns']['payload']['aps']
            self.assertEqual(aps['badge'], 4)
            self.assertEqual(aps['mutable-content'], 1)
            self.assertEqual(aps['alert'], msg['notification'])

    def test_alerts_respect_independent_choices(self):
        prefs = SimpleNamespace(push_fio_daily=False, push_fio_updates=True)
        notice = SimpleNamespace(notification_type='SYSTEM', data=dict(type='fio_alert', fio_event='digest'))
        self.assertFalse(fcm.fio_push_allowed(prefs, notice))
        notice.data['fio_event'] = 'transfer'
        self.assertTrue(fcm.fio_push_allowed(prefs, notice))
        prefs.push_fio_updates = False
        self.assertFalse(fcm.fio_push_allowed(prefs, notice))
        for msg in self.messages('SYSTEM', type='fio_alert', fio_event='transfer'):
            self.assertEqual(msg['data']['fio_face'], 'listening')

    def test_other_alerts_unchanged(self):
        for kind, metadata in [('SECURITY', dict(type='assistant_daily')), ('PAYMENT_RECEIVED', {}),
                               ('SYSTEM', dict(type='agent_task', fio_event='payment')),
                               ('SYSTEM', dict(type='assistant_daily', smart_account_event='payment')),
                               ('SYSTEM', dict(type='pay_later')), ('SYSTEM', dict(type='other'))]:
            for msg in self.messages(kind, **metadata):
                self.assertEqual(msg['notification'], {'title': 'Original', 'body': 'Texto'})
                self.assertNotIn('fio_face', msg['data'])
                self.assertNotIn('image', msg['android']['notification'])
                self.assertNotIn('mutable-content', msg['apns']['payload']['aps'])

    def test_events(self):
        for event, face in [('review', 'review'), ('failed', 'concerned'), ('negotiation', 'working')]:
            data = dict(notification_type='SYSTEM', data_type='whatsapp_link', data_fio_event=event)
            self.assertEqual(presentation(data, 'Title', 'Body').face, face)

    def test_public_images(self):
        def read(face):
            path = '/graphql/fio/v1/push/' + face + '.png'
            match = resolve(path)
            return match.func(RequestFactory().get(path), **match.kwargs)

        for face in FACES:
            response = read(face)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], 'image/png')
            self.assertLess(len(response.content), 1000000)
            self.assertEqual(response.content[16:20], response.content[20:24])
        with self.assertRaises(Http404):
            read('unknown')
