import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from datetime import timedelta

from inbox.models import SupportConversation, SupportMessage
from users.models import Account
from ramps import vexpay as vx, vexpay_recovery as recovery
from ramps.models import RampTransaction
from ramps.vexpay_client import VexPayError
from ramps.ve_pagomovil import VePagoMovilError


@override_settings(VE_PAGOMOVIL_TOPUP_ENABLED=True, CUSD_CONVERSION_FEE_ENABLED=False,
                   VE_PAGOMOVIL_TOPUP_PROVIDER='vexpay', VEXPAY_MIN_CONVERSION_USDT='1')
class ReceiptTests(TestCase):
    def stub(self, name, **kwargs):
        p = patch(name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def setUp(self):
        self.stub('ramps.signals._notify_ramp_status')
        self.stub('config.ops_alerts.send_ops_alert')
        self.stub('ramps.vexpay_recovery.cache.add', return_value=True)
        self.missing = self.stub('security.face_step_up.missing_face_step_up', return_value='')
        self.claim = self.stub('security.face_step_up.claim_on_ramp_check', return_value=(True, 1))
        self.user = get_user_model().objects.create(username='recovery', firebase_uid='recovery')
        self.account, _ = Account.objects.get_or_create(user=self.user, account_type='personal', account_index=0)
        self.account.bsc_address = '0x' + '23'*20
        self.account.save()
        self.terms = dict(payout_available=True, minimum_conversion_usdt='1', minimum_payout_usdt='1',
                          payin_fee_percent='1', spread_percent='1', payout_fee_usdt='0.5')
        self.stub('ramps.vexpay.fee_terms', return_value=self.terms)
        self.client_api = self.stub('ramps.vexpay_topup._client').return_value
        self.client_api.payment_methods.return_value = {'methods':[dict(method='pago_movil', available=True)]}
        self.client_api.receiving_account.return_value = dict(configured=True, bankCode='0169',
            identification='J123', phone='04141234567')
        self.client_api.quote_usd.return_value = {'rate':'1000'}
        self.client_api.pago_movil_verify.return_value = dict(status='PENDING', paymentId='pid')
        self.source = self.order()
        self.data = dict(reference='000099981', date=vx._bank_today().isoformat(), ves='75835.00',
                         bank='0108', receiver='04141234567')
        self.belt = SimpleNamespace(viewer=SimpleNamespace(user=self.user,account=self.account,
            account_type='personal',request_meta={'HTTP_X_CONFIO_VE_RECOVERY':'1'}), photo_now=True,
            can_navigate=True,waiting_for_team=False,result=SimpleNamespace(declined=False))
        thread = SupportConversation.objects.create(user=self.user, account=self.account)
        self.message = SupportMessage.objects.create(conversation=thread, sender_type='AGENT',body='receipt',
            metadata={'ai':True,'actions':[{'type':'ve_recovery'}],'ve_receipt':dict(self.data, sources=[self.source.pk])})

    def order(self):
        row = vx.reserve_on_ramp(user=self.user, account=self.account, usd_amount=Decimal('90'),
            method='pago_movil',terms=self.terms,payer=dict(phone='58' + '412' + '0'*7,bank_code=108,cedula='V12345678'))
        return vx._update(row.pk, status='FAILED', detail='cancelled_by_user', phase='created',
             expected_ves='90000',receiving_account=dict(phone='04141234567',bank_code='0169',identification='J123'))

    def recover(self):
        return recovery.recover(self.user,self.account,str(self.message.pk))

    def test_auto_match_two_orders_one_payer_no_write(self):
        second=self.order()
        self.assertTrue(recovery.propose(self.belt,self.data)['ok'])
        self.assertEqual(self.belt.result.ve_receipt['sources'],[second.pk,self.source.pk])
        self.client_api.pago_movil_verify.assert_not_called()
        vx._update(second.pk,payer=dict(phone='58' + '412' + '1'*7,bank_code=108,cedula='V12345678'))
        self.assertIn('error',recovery.propose(self.belt,self.data))

    def test_recovery(self):
        row=self.recover()
        self.assertEqual(row.status,'PROCESSING')
        self.assertEqual(self.recover().pk,row.pk)
        self.assertEqual(self.client_api.pago_movil_verify.call_count,1)
        sent=self.client_api.pago_movil_verify.call_args.kwargs
        self.assertEqual(sent['reference'],'000099981')
        self.assertEqual(sent['usd_amount'],Decimal('75.83'))
        self.assertEqual(sent['onward'].address,self.account.bsc_address)
        self.source.refresh_from_db()
        self.assertEqual(self.source.status,'FAILED')
        with self.assertRaises(VePagoMovilError):
            recovery.check_duplicate('099981',self.data['date'])

    def test_no_face_no_reservation(self):
        self.missing.return_value='face'
        with self.assertRaises(VePagoMovilError) as ctx:
            self.recover()
        self.assertEqual(ctx.exception.next_step,'face_check')
        self.missing.return_value=''
        self.claim.return_value=(False,None)
        with self.assertRaises(VePagoMovilError):
            self.recover()
        self.assertEqual(RampTransaction.objects.filter(actor_user=self.user).count(),1)
        self.client_api.pago_movil_verify.assert_not_called()

    def test_wrong_receiver_or_owner_or_stale(self):
        self.client_api.receiving_account.return_value['phone']='04141234568'
        with self.assertRaises(VePagoMovilError):
            self.recover()
        other=get_user_model().objects.create(username='someone',firebase_uid='someone')
        with self.assertRaises(VePagoMovilError):
            recovery.recover(other,self.account,str(self.message.pk))
        SupportMessage.objects.filter(pk=self.message.pk).update(created_at=timezone.now()-timedelta(days=2))
        with self.assertRaises(VePagoMovilError):
            self.recover()
        self.claim.assert_not_called()

    def test_wrong_or_incomplete_proof(self):
        for field,value in [('reference','123'),('ves','1e5'),('date','2000-01-01'),('bank','0102'),
                            ('receiver','04141234560')]:
            self.assertIn('error',recovery.propose(self.belt,dict(self.data,**{field:value})))
        self.belt.photo_now=False
        self.assertIn('error',recovery.propose(self.belt,self.data))

    def test_uncertain_outcome_never_reposts(self):
        self.client_api.pago_movil_verify.side_effect=VexPayError('timeout',status=503)
        self.assertEqual(self.recover().status,'PROCESSING')
        row=self.recover()
        self.assertEqual(row.status,'PROCESSING')
        self.client_api.get_payment_by_ref.side_effect=VexPayError('missing',status=404)
        vx.sync_vexpay_ramp(row,self.client_api)
        self.client_api.pago_movil_verify.assert_called_once()

    def test_mismatch_never_offers_new_payment(self):
        self.client_api.pago_movil_verify.side_effect=VexPayError('AMOUNT_MISMATCH',status=400)
        with self.assertRaises(VePagoMovilError):
            self.recover()
        self.assertEqual(self.recover().status,'FAILED')
        self.assertIsNone(vx.active_order(self.user))

    @override_settings(OPENAI_API_KEY='test-key')
    def test_chat_to_graphql(self):
        import graphene
        from assistant import service
        from assistant.tests import call_response, text_response, _photo
        from ramps import ve_pagomovil_schema as api
        post = self.stub('assistant.engine._openai_post', side_effect=[
            call_response('match_pago_movil_receipt', json.dumps(self.data)), text_response('OK')])
        outcome = service.ask(self.user,self.account,None,dict(account_type='personal',account_index=0,business_id=None),
            'Mi Pago Móvil no aparece',photo=(_photo(),'image/jpeg'),request_meta=self.belt.viewer.request_meta)
        self.assertIn('match_pago_movil_receipt',[x['name'] for x in post.call_args_list[0].args[0]['tools']])
        self.assertIn('No pagues de nuevo',outcome.reply_message.body)
        self.assertEqual(outcome.actions,[{'type':'ve_recovery'}])
        self.client_api.pago_movil_verify.assert_not_called()
        self.stub('ramps.ve_pagomovil_schema._preflight',return_value=(self.user,self.account))
        schema=graphene.Schema(query=api.Query, mutation=api.Mutation)
        result=schema.execute('mutation($id: ID!){ recoverPagoMovil(messageId:$id){ success status error } }',
                              variable_values={'id':str(outcome.reply_message.pk)})
        self.assertFalse(result.errors)
        self.assertTrue(result.data['recoverPagoMovil']['success'],result.data)
        self.client_api.pago_movil_verify.assert_called_once()

    def test_credit_notice_waits_for_conversion(self):
        note=self.stub('assistant.service.post_system_note')
        row=self.recover()
        recovery.notify_credit(row.pk)
        note.assert_not_called()

    def test_disabled_or_changed_wallet(self):
        with self.settings(VE_PAGOMOVIL_TOPUP_ENABLED=False):
            with self.assertRaises(VePagoMovilError):
                self.recover()
        self.account.bsc_address='0x'+'98'*20
        with self.assertRaises(VePagoMovilError):
            self.recover()
        self.claim.assert_not_called()
