"""Review 2026-12-14.

- Every Bolivian withdrawal since 12-07 was refused by the provider and refunded in ~15 minutes. Ismael asked twice
  and only heard "fallido, no puedo ver el motivo"; «Tu día» said it was unclear what happened to his money and
  counted Guillermo's refunds as money "de personas".
- Guillermo, verified with his Bolivian ID while paying in Brazil, was told three times he needed a Bolivian ID.
- "Toca el botón de abajo para elegir cómo quieres llamarme" with no button.
- «Tu día» redacted "EE.UU.," as a link.
- Asked how to switch the app to English, he was told to change his phone's language.
"""
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from users.models import User

from .engine import Viewer, refunded_receipts, topup_status_data

RECEIPT = '0xD450FBFC2C3438ABC7DEBC9F0EBDE4C3D9CCA88EE7967FC366F77C020E502D0F'


def refunded_meta(status='REFUND_DELIVERED', receipt=RECEIPT, delivered='2026-12-13T17:16:22.576Z'):
    return {'koywe_status': status, 'payment_details': {'symbolIn': 'USDT BSC',
        'statusDetails': 'The payment data failed validation checks',
        'refund': {'dates': {'deliveredDate': delivered if status == 'REFUND_DELIVERED' else None},
                   'transactionReceipt': receipt if status == 'REFUND_DELIVERED' else None}}}


class RefundedWithdrawalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ismael-refund', firebase_uid='uid-ismael-refund')
        self.other = User.objects.create_user(username='other-refund', firebase_uid='uid-other-refund')
        self.viewer = Viewer(user=self.user, account=None, account_type='personal', business_id=None,
                             is_business_owner=False, tz=ZoneInfo('America/La_Paz'))

    def ramp(self, user=None, direction='off_ramp', status='FAILED', meta=None, detail='refund_delivered'):
        from ramps.models import RampTransaction
        return RampTransaction.objects.create(
            provider='koywe', direction=direction, status=status, actor_user=user or self.user,
            fiat_amount=Decimal('490.46'), fiat_currency='BOB', status_detail=detail,
            metadata=refunded_meta() if meta is None else meta)

    def test_a_refunded_withdrawal_says_the_money_came_back(self):
        self.ramp()
        (item,) = topup_status_data(self.viewer)['movimientos']
        self.assertEqual(item['estado'], 'fallida')
        self.assertEqual(item['devolucion'], 'el dinero volvió a su saldo en Confío el 2026-12-13 13:16')
        self.assertIn('ya volvió a su saldo', item['que_hacer'])
        self.assertIn('nunca digas que no sabes qué pasó con su dinero', item['que_hacer'])

    def test_a_refund_on_its_way(self):
        self.ramp(meta=refunded_meta('REFUND_IN_PROGRESS'), detail='refund_in_progress')
        (item,) = topup_status_data(self.viewer)['movimientos']
        self.assertIn('está devolviendo', item['devolucion'])

    def test_a_polygon_refund_is_not_said_to_be_back(self):
        meta = refunded_meta()
        meta['payment_details']['symbolIn'] = 'USDC Polygon'
        self.ramp(meta=meta)
        (item,) = topup_status_data(self.viewer)['movimientos']
        self.assertIn('todavía tiene que volver', item['devolucion'])

    def test_a_bad_refund_date_never_breaks_the_list(self):
        for date in ('2026-12-13T17:16:22', '2026-02-30T10:00:00Z', 'nonsense'):
            self.ramp(meta=refunded_meta(delivered=date))
        for item in topup_status_data(self.viewer)['movimientos']:
            self.assertEqual(item['devolucion'], 'el dinero volvió a su saldo en Confío')

    def test_no_refund_line_without_a_refund(self):
        self.ramp(meta={'koywe_status': 'REJECTED'}, detail='')
        self.ramp(direction='on_ramp')  # a top-up is never "returned to your balance"
        for item in topup_status_data(self.viewer)['movimientos']:
            self.assertNotIn('devolucion', item)

    def test_refund_receipts_are_the_accounts_own(self):
        self.ramp()
        self.assertEqual(refunded_receipts(self.viewer, [RECEIPT.lower(), '0xabc']), {RECEIPT.lower()})
        other_hash = '0x' + '1' * 64
        self.ramp(user=self.other, meta=refunded_meta(receipt=other_hash))
        self.assertEqual(refunded_receipts(self.viewer, [other_hash]), set())
        self.assertEqual(refunded_receipts(self.viewer, []), set())

    def test_movement_rows_of_a_refund_are_labelled(self):
        from . import engine
        self.ramp()
        rows = [SimpleNamespace(row_id=1, direction='received', when=timezone.now() - timedelta(hours=1),
                                kind='p2p_receive', amount=Decimal('43.81'), counterparty_name='Depósito externo',
                                category=None),
                SimpleNamespace(row_id=2, direction='received', when=timezone.now() - timedelta(hours=2),
                                kind='p2p_receive', amount=Decimal('5'), counterparty_name='Ana', category=None)]

        class Hashes:
            def filter(self, **kw):
                return self

            def exclude(self, **kw):
                return self

            def values_list(self, *fields, flat=False):
                return [] if flat else [(1, RECEIPT), (2, '0x' + '2' * 64)]

        with mock.patch('users.cashflow.month_movements', side_effect=[rows] + [[]] * 10), \
                mock.patch('users.models_unified.UnifiedTransactionTable.objects', Hashes()):
            moves = {m['id']: m for m in engine.movements_data(self.viewer, 0, 'income')['movimientos']}
        self.assertEqual(moves[1]['tipo'], engine.REFUND_LABEL)
        self.assertEqual(moves[1]['contraparte'], engine.REFUND_COUNTERPARTY)
        self.assertEqual(moves[2]['contraparte'], 'Ana')
        self.assertNotEqual(moves[2]['tipo'], engine.REFUND_LABEL)


class IdentityCountriesTests(SimpleTestCase):
    def test_the_line_names_the_countries(self):
        from .prompts import identity_line
        line = identity_line('other_country', (['Bolivia'], 'Brasil'))
        self.assertIn('verificada con un documento de Bolivia, no de Brasil', line)
        self.assertIn('Nunca le digas que le falta un documento de Bolivia', line)
        self.assertIn('documentos de Bolivia y Perú, no de Brasil',
                      identity_line('other_country_in_review', (['Bolivia', 'Perú'], 'Brasil')))

    def test_a_local_account_needs_no_document_of_the_rail_country(self):
        from .prompts import identity_line
        self.assertIn('necesita uno de Brasil', identity_line('other_country', (['Bolivia'], 'Brasil')))
        line = identity_line('other_country', (['Bolivia'], 'Brasil'), local_account=True)
        self.assertNotIn('necesita uno de Brasil', line)
        self.assertIn('un documento de Bolivia, no de Brasil', line)

    def test_without_countries_or_other_statuses_the_line_is_plain(self):
        from .prompts import identity_line
        self.assertEqual(identity_line('other_country'), 'Identidad: verificada con un documento de otro país.\n')
        self.assertEqual(identity_line('verified', (['Bolivia'], 'Brasil')), 'Identidad: verificada.\n')
        self.assertEqual(identity_line(None), '')

    def test_the_prompt_carries_it(self):
        from .prompts import build_system_prompt
        prompt = build_system_prompt(first_name='Guillermo', account_label='personal', country='BO', screen='Home',
                                     local_now='2026-12-12 11:17', destinations=[], identity='other_country',
                                     identity_countries=(['Bolivia'], 'Brasil'))
        self.assertIn('un documento de Bolivia, no de Brasil', prompt)

    def test_engine_names_them_from_documents(self):
        from .engine import _identity_countries
        viewer = SimpleNamespace(user=object())
        with mock.patch('security.identity_status.verified_document_countries', return_value=['BO']), \
                mock.patch('ramps.rail_country.primary_rail_country', return_value='BR'):
            self.assertEqual(_identity_countries(viewer), (['Bolivia'], 'Brasil'))
        with mock.patch('security.identity_status.verified_document_countries', return_value=[]), \
                mock.patch('ramps.rail_country.primary_rail_country', return_value='BR'):
            self.assertIsNone(_identity_countries(viewer))


class PetButtonPromiseTests(SimpleTestCase):
    def run_guard(self, reply, offered=('customize_pet', 'act_here')):
        from .engine import TurnResult, _keep_button_promise
        result = TurnResult(reply=reply)
        belt = SimpleNamespace(viewer=SimpleNamespace(), waiting_for_team=False)
        with mock.patch('assistant.here.specs', return_value=[{'name': name} for name in offered]):
            _keep_button_promise(belt, result)
        return result

    def test_the_promised_selector_is_made(self):
        said = ('Y claro, puedes cambiarme el nombre (y hasta el personaje o el color si quieres). Toca el botón de '
                'abajo para elegir cómo quieres llamarme.')
        result = self.run_guard(said)
        self.assertEqual(result.actions, [{'type': 'do', 'target': 'customize_pet', 'label': 'Elegir mi mascota'}])
        self.assertEqual(result.tools[-1]['name'], 'customize_pet:auto')
        self.assertEqual(result.reply, said)

    def test_left_alone(self):
        said = 'Toca el botón de abajo para elegir tu personaje.'
        self.assertEqual(self.run_guard(said, offered=('act_here',)).actions, [])
        for plain in ('Toca el botón de abajo para ver el personaje de tu equipo.',
                      'Toca el botón de abajo para cambiar tu nombre de usuario.',
                      'Toca el botón de abajo para abrir WhatsApp e invitar a tu amiga.'):
            self.assertNotIn('customize_pet', [a['target'] for a in self.run_guard(plain).actions], plain)


class LinkRedactionTests(SimpleTestCase):
    def test_eeuu_with_punctuation_is_not_a_link(self):
        from .gmail.text import redact_links
        for text in ('acciones y los ETF de EE.UU., Bitcoin o el oro', 'acciones de EE.UU.: Apple',
                     'acciones (EE.UU.), oro', 'acciones de EE.UU.; oro'):
            self.assertNotIn('[enlace]', redact_links(text), text)
        for text in ('mira evil.com, ya', 'entra a (pago.example.org).'):
            self.assertIn('[enlace]', redact_links(text), text)


class AppLanguageFaqTests(SimpleTestCase):
    def test_faq_says_the_screens_are_spanish_only(self):
        text = (Path(__file__).parent / 'faq.md').read_text(encoding='utf-8')
        self.assertIn('las pantallas de Confío están solo en español', text)
        self.assertIn('cambiar el idioma del teléfono no las cambia', text)
