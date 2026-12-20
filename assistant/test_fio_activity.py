from datetime import timedelta
from types import SimpleNamespace
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from . import fio_activity as fio


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class CueTests(SimpleTestCase):
    def test_amounts_are_only_for_an_explicit_final_quote(self):
        def quote(text, sender='contacto'):
            return fio.explicit_discount([{'de': sender, 'texto': text}])
        self.assertTrue(quote('Antes MXN 540, ahora MXN 450.'))
        self.assertTrue(quote('De R$ 79,90 por R$ 60,00'))
        for text in ['MXN 540', 'de USD 50 a MXN 40', 'de $30 a $40', 'de $20 a $20',
                     'de $30 a $0', 'de $100 a $90 si compras 2', 'sin oferta', 'de $50 a $49?']:
            self.assertFalse(quote(text))
        self.assertFalse(quote('de $100 a $90', 'ella'))

    def test_search_is_scoped(self):
        fio.search_seen(7)
        self.assertTrue(fio.has_search(7))
        self.assertFalse(fio.has_search(8))

    def test_notice_expiration_and_source(self):
        m = SimpleNamespace(sender_type='AGENT', sender_user_id=None, created_at=timezone.now(),
                            metadata={'ai': True, 'daily_brief': True})
        self.assertEqual(fio.notice_pose(m), 'brief')
        m.sender_user_id = 4
        self.assertIsNone(fio.notice_pose(m))
        m.sender_user_id = None
        m.metadata = {'ai': True, 'fio_discount': True, 'notice': 'whatsapp-errand:17'}
        self.assertEqual(fio.notice_pose(m), 'deal')
        m.created_at -= timedelta(hours=2)
        self.assertIsNone(fio.notice_pose(m))
