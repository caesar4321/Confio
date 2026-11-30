"""Review of 2026-11-30: a paid top-up was read as the failed one created after it (Jhon, Argentina), and the
chat said screenshots can't be sent on builds that send photos."""
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from users.models import User

from .engine import Viewer, topup_status_data


class PaidTwinTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='jhon-ramp', firebase_uid='uid-jhon-ramp')
        self.viewer = Viewer(user=self.user, account=None, account_type='personal', business_id=None,
                             is_business_owner=False, tz=ZoneInfo('America/Argentina/Buenos_Aires'))

    def ramp(self, status, minutes_ago, amount='15000', **kw):
        from ramps.models import RampTransaction
        row = RampTransaction.objects.create(provider='koywe', direction='on_ramp', status=status,
                                             actor_user=self.user, fiat_amount=Decimal(amount), fiat_currency='ARS',
                                             **kw)
        RampTransaction.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(minutes=minutes_ago))
        return row

    def moves(self):
        return topup_status_data(self.viewer)['movimientos']

    def test_the_failed_order_points_at_the_completed_one_before_it(self):
        self.ramp('COMPLETED', 40, final_amount=Decimal('8.04'), completed_at=timezone.now() - timedelta(minutes=28))
        self.ramp('FAILED', 20)
        failed = next(m for m in self.moves() if m['estado'] == 'fallida')
        self.assertIn('sí se completó', failed['que_hacer'])
        self.assertIn('US$8.04', failed['que_hacer'])

    def test_no_twin_for_another_amount_an_order_after_or_long_before(self):
        self.ramp('COMPLETED', 40, amount='20000', final_amount=Decimal('10'))
        self.ramp('COMPLETED', 5, final_amount=Decimal('8'))          # created after the failed one
        self.ramp('COMPLETED', 600, final_amount=Decimal('8'))        # 10 h before
        self.ramp('FAILED', 20)
        failed = next(m for m in self.moves() if m['estado'] == 'fallida')
        self.assertNotIn('sí se completó', failed.get('que_hacer', ''))


class ScreenshotFaqTests(TestCase):
    def test_new_builds_are_told_photos_can_be_sent(self):
        from .prompts import faq_text
        conversation = faq_text(dex=True, conversation=True)
        tabs = faq_text(dex=True, conversation=False)
        self.assertNotIn('no se pueden enviar capturas', conversation)
        self.assertIn('enviarme una captura con el botón de imagen', conversation)
        self.assertIn('no se pueden enviar capturas', tabs)
        self.assertTrue((Path(__file__).resolve().parent / 'faq.md').exists())
