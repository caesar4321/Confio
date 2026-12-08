"""Review 2026-12-08, the smaller ones.

- Guillermo was told «Te dejo ambas tarjetas abajo» over one card.
- Pedro, in Chile, asked three times to send by Pago Móvil to someone new and was sent to the Agenda each time: the
  chat forms that do it were offered to Venezuelan accounts only.
"""
from unittest.mock import patch

from django.test import TestCase

from .test_review32 import HOME_CHAT, _belt


class CardCountTests(TestCase):
    def kept(self, reply, cards=('verification',)):
        from .engine import _keep_card_count

        belt = _belt(dict(HOME_CHAT))
        for key in cards:
            self.assertTrue(belt.navigate(key, open_now=False).get('ok'), key)
        belt.result.reply = reply
        _keep_card_count(belt, belt.result)
        return belt.result.reply, [a.get('destination') for a in belt.result.actions if a.get('type') == 'card']

    def test_guillermos_reply_says_what_is_there(self):
        reply = ('Para hacerlo, recargas en Confío desde Brasil con Pix y luego retiras esos dólares a tu cuenta '
                 'bancaria en Bolivia.\n\nSolo recuerda que primero debes agregar tu documento brasileño en '
                 'Verificación para habilitar las recargas desde Brasil. Te dejo ambas tarjetas abajo para que '
                 'empieces cuando quieras.')
        text, cards = self.kept(reply)
        self.assertIn('Te dejo la tarjeta abajo para que empieces cuando quieras.', text)
        self.assertEqual(cards, ['verification'])

    def test_a_second_screen_named_by_its_name_is_added(self):
        text, cards = self.kept('Primero completa Verificación y después entra a Recargar. Te dejo las dos tarjetas '
                                'abajo.')
        self.assertEqual(sorted(cards), ['top_up', 'verification'])
        self.assertIn('las dos tarjetas', text)

    def test_cualquiera_de_and_three(self):
        text, _cards = self.kept('Toca cualquiera de las tres tarjetas.', cards=('verification', 'receive'))
        self.assertEqual(text, 'Toca las tarjetas.')

    def test_enough_cards_or_no_claim_changes_nothing(self):
        reply = 'Te dejo ambas tarjetas abajo.'
        self.assertEqual(self.kept(reply, cards=('verification', 'receive'))[0], reply)
        self.assertEqual(self.kept('Te dejo la tarjeta abajo.')[0], 'Te dejo la tarjeta abajo.')
        # No card at all is _keep_card_promise's case, never touched here.
        self.assertEqual(self.kept(reply, cards=())[0], reply)

    def test_other_cards_and_quotes_are_not_a_claim(self):
        for reply in ('Puedes recargar con tus dos tarjetas de crédito.',
                      'Ana te escribió: "usé las dos tarjetas ayer". Te dejo la tarjeta abajo.',
                      'Las dos tarjetas de débito sirven.'):
            self.assertEqual(self.kept(reply)[0], reply)

    def test_a_form_counts_as_what_is_under_the_reply(self):
        from .test_review32 import _belt as make

        belt = make(dict(HOME_CHAT))
        belt.navigate('verification', open_now=False)
        belt.result.actions.append({'type': 'form', 'target': 'agenda_pagomovil', 'label': 'x'})
        belt.result.reply = 'Abajo tienes las dos tarjetas: el formulario y Verificación.'
        from .engine import _keep_card_count
        _keep_card_count(belt, belt.result)
        self.assertEqual(belt.result.reply, 'Abajo tienes las dos tarjetas: el formulario y Verificación.')

    def test_only_the_claim_is_rewritten_and_its_capital_kept(self):
        text, _ = self.kept('Toca las dos tarjetas de abajo. Las dos tarjetas de crédito no cambian.')
        self.assertEqual(text, 'Toca la tarjeta de abajo. Las dos tarjetas de crédito no cambian.')
        self.assertEqual(self.kept('Ambas tarjetas, abajo.')[0], 'La tarjeta, abajo.')


class PagoMovilFormsAbroadTests(TestCase):
    def forms(self, country, sends=True, ready=True):
        from . import here

        belt = _belt(dict(HOME_CHAT))
        belt.payments_ready = lambda: ready
        with patch('security.geo.country_of', return_value=country), \
                patch('ramps.ve_pagomovil.enabled', return_value=sends), \
                patch('ramps.ve_pagomovil.client_supports', return_value=sends):
            return here.forms_for(belt.viewer, belt)

    def test_a_sender_in_chile_gets_both_forms(self):
        forms = self.forms('CL')
        self.assertIn('agenda_pagomovil', forms)
        self.assertIn('pagomovil_payment', forms)

    def test_without_the_send_rail_only_venezuela_keeps_its_agenda(self):
        self.assertNotIn('agenda_pagomovil', self.forms('CL', sends=False))
        self.assertIn('agenda_pagomovil', self.forms('VE', sends=False))
        self.assertNotIn('pagomovil_payment', self.forms('VE', sends=False))

    def test_the_payment_form_still_needs_prepared_payments(self):
        self.assertNotIn('pagomovil_payment', self.forms('CL', ready=False))


class RefusedSendTests(TestCase):
    """Told «el equipo te escribirá», Pedro waited on a team nobody had told: a refused send says what fixes it."""

    def row(self, phase='payout_failed', **section):
        from types import SimpleNamespace
        return SimpleNamespace(direction='off_ramp', status='PROCESSING', country_code='VE', provider='pagoasap',
                               actor_business_id=None,
                               status_detail='needs_review:payout_failed:invalid_phone_number',
                               metadata={'ve_send': dict(phase=phase, **section)})

    def test_the_agenda_correction_is_the_way(self):
        from .engine import _refused_send_step
        step = _refused_send_step(self.row())
        self.assertIn('el número de teléfono', step['que_hacer'])
        self.assertIn('sale de nuevo solo', step['que_hacer'])

    def test_other_sends_say_nothing(self):
        from .engine import _refused_send_step
        self.assertEqual(_refused_send_step(self.row(phase='payout_pending')), {})
        self.assertEqual(_refused_send_step(self.row(funding_sender='0xabc')), {})
        limit = self.row()
        limit.status_detail = 'needs_review:payout_failed:refused:Partner Limit Exceeded'
        self.assertEqual(_refused_send_step(limit), {})
