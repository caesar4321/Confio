"""Pedro's Pago Móvil send was refused for a wrong number (2026-12-08). He fixed the contact in his Agenda and
waited on a team message nobody had sent: now the correction sends it again by itself, and the refusal tells him so.
"""
from unittest import mock

from django.test import TestCase

from payment_accounts import agenda
from ramps import ve_send
from ramps.models import RampTransaction
from ramps.pagoasap_client import PagoAsapError
from users.models import Account, User

from . import test_ve_send as core
from .test_ve_send import BENEFICIARY, WALLET, pagoasap_client

_ops_alert = mock.patch('config.ops_alerts.send_ops_alert', return_value=True)


def setUpModule():
    _ops_alert.start()


def tearDownModule():
    _ops_alert.stop()


class OwnerCorrectionTests(TestCase):
    _ramp = core.SendCoreTests._ramp
    _funded = core.SendCoreTests._funded
    _pay = core.SendCoreTests._pay

    def setUp(self):
        self.user = User.objects.create_user(username='ve-fix', firebase_uid='ve-fix')
        self.account = Account.objects.create(user=self.user, account_type='personal', bsc_address=WALLET)

    def refused(self, **section):
        with mock.patch('notifications.utils.create_notification') as notify:
            ramp = self._pay(self._funded(**section), pagoasap_client(
                create=PagoAsapError('bad', status=400, code='invalid_phone_number')))
        self.assertEqual(ve_send._phase(ramp), 'payout_failed')
        return ramp, notify

    def save(self, **overrides):
        values = dict(label='', relationship='third_party', holder_name='María Pérez', cedula='12345678',
                      phone='0414 1234567', bank_code='134')
        values.update(overrides)
        with mock.patch('ramps.tasks.sync_ve_pagomovil_order') as task, \
                self.captureOnCommitCallbacks(execute=True):
            agenda.save_ve_pagomovil(self.account, **values)
        return task

    def test_the_refusal_tells_the_sender_how_it_goes_out_again(self):
        _ramp, notify = self.refused()
        self.assertEqual(notify.call_count, 1)
        self.assertIn('corrige el contacto en tu Agenda y lo reenviamos solo', notify.call_args.kwargs['message'])

    def test_a_corrected_number_in_the_agenda_sends_it_again_under_a_new_key(self):
        ramp, _ = self.refused()
        old_key = ve_send._section(ramp)['payout_key']
        task = self.save(phone='0414 7654321')
        ramp = RampTransaction.objects.get(pk=ramp.pk)
        section = ve_send._section(ramp)
        self.assertEqual(section['beneficiary'], dict(BENEFICIARY, phone='584147654321'))
        self.assertEqual(section['beneficiary_changed_by'], ve_send.OWNER_CORRECTION)
        self.assertEqual(section['retried_by'], ve_send.OWNER_CORRECTION)
        self.assertEqual(ve_send._phase(ramp), 'settled')
        task.delay.assert_called_once_with(ramp.pk)
        client = pagoasap_client()
        ramp = self._pay(ramp, client)
        self.assertEqual(client.create_payout.call_args.kwargs['phone'], '04147654321')
        self.assertNotEqual(ve_send._section(ramp)['payout_key'], old_key)

    def test_another_person_or_an_unchanged_contact_never_redirects_it(self):
        ramp, _ = self.refused()
        self.save(holder_name='Otra', cedula='87654321', phone='0424 7654321')  # two fields: someone else
        self.save()  # the very same details: nothing corrected
        self.assertEqual(ve_send._phase(RampTransaction.objects.get(pk=ramp.pk)), 'payout_failed')

    def test_another_account_or_a_send_in_flight_is_untouched(self):
        ramp, _ = self.refused()
        other = Account.objects.create(user=User.objects.create_user(username='x', firebase_uid='x'),
                                       account_type='personal', bsc_address='0x' + '99' * 20)
        self.assertEqual(ve_send.correct_from_agenda(other, dict(BENEFICIARY, phone='584147654321')), [])
        paying = self._funded()
        self.assertEqual(ve_send.correct_from_agenda(self.account, dict(BENEFICIARY, phone='584147654321')),
                         [ramp.pk])
        self.assertEqual(ve_send._phase(RampTransaction.objects.get(pk=paying.pk)), 'settled')
        self.assertEqual(ve_send._section(RampTransaction.objects.get(pk=paying.pk))['beneficiary'], BENEFICIARY)

    def test_an_automatic_payment_keeps_the_recipient_its_owner_signed(self):
        ramp = self._funded(funding_sender='0x' + '55' * 20, payout_key='k:payout:0')
        ve_send._update(ramp.pk, phase='payout_failed')
        self.assertFalse(ve_send._owner_may_correct(ramp))
        self.assertEqual(ve_send.correct_from_agenda(self.account, dict(BENEFICIARY, phone='584147654321')), [])
        self.assertEqual(ve_send._phase(RampTransaction.objects.get(pk=ramp.pk)), 'payout_failed')

    def test_a_limit_refusal_stays_with_ops_and_tells_nobody_to_edit_contacts(self):
        with mock.patch('notifications.utils.create_notification') as notify:
            ramp = self._pay(self._funded(), pagoasap_client(
                create=PagoAsapError('limit', status=403, code='Partner Limit Exceeded')))
        self.assertEqual(ve_send._phase(ramp), 'payout_failed')
        notify.assert_not_called()
        self.assertEqual(ve_send.correct_from_agenda(self.account, dict(BENEFICIARY, phone='584147654321')), [])

    def test_a_business_contact_or_a_banned_sender_never_resends(self):
        self.refused()
        business = mock.Mock(user=self.user, bsc_address=WALLET, account_type='business')
        self.assertEqual(ve_send.correct_from_agenda(business, dict(BENEFICIARY, phone='584147654321')), [])
        with mock.patch('security.utils.check_user_banned', return_value=(True, 'banned')):
            self.assertEqual(ve_send.correct_from_agenda(self.account, dict(BENEFICIARY, phone='584147654321')),
                             [])
