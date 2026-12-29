from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import Mock
from django.test import SimpleTestCase
from ramps.vexpay import estimate_usdt
from .fio_receipt import breakdown
from .fio_followup import prepare
from .fio_review import context


class FollowupTests(SimpleTestCase):
    def setUp(self):
        self.belt = NS(viewer=NS(account_type='personal', is_employee=False), guide_note='',
                       get_topup_status=Mock(return_value={'disponible': True, 'infinia': {
                           'disponible': True, 'movimientos': [{'monto': '123 MXN', 'secret': 'unsafe'}]}}))
        self.result = NS(tools=[], reply='')

    def ask(self, before, question):
        return prepare(self.belt, [NS(sender_type='AGENT', body=before),
                       NS(sender_type='USER', body=question)], self.result)

    def test_lookup(self):
        self.ask('Did the transfer arrive?', 'Not yet,.. maybe it went back')
        self.assertIn('123 MXN', self.belt.guide_note)
        self.assertNotIn('unsafe', self.belt.guide_note)
        self.belt.get_topup_status.assert_called_once()

    def test_vexpay_language(self):
        self.ask('Recarga', '¿Cuánto llega por Pago Móvil?')
        self.assertIn('estimado', self.belt.guide_note)

    def test_ignore(self):
        self.ask('Did you get my email?', 'Not yet')
        self.belt.viewer.is_employee = True
        self.ask('transfer', 'Not yet')
        self.belt.get_topup_status.assert_not_called()

    def test_rate(self):
        self.belt.get_exchange_rate = lambda: dict(disponible=True, moneda='BOB',
            un_dolar_son='12,5 bolivianos', actualizado='hoy')
        self.assertTrue(self.ask('¿Calculo esa tasa para tu presupuesto?', '125 bs'))
        self.assertIn('10,00', self.result.reply)
        self.assertFalse(self.ask('¿Vas a recargar?', '125 bs'))

    def test_content(self):
        self.assertIn('trabajo', context(self.belt.viewer, 'Y como ganó plata ?'))
        self.assertIn('composición', context(self.belt.viewer, 'diseño gráfico'))

    def test_preview_and_actual(self):
        terms = dict(payin_fee_percent='2', spread_percent='1.5', payout_fee_usdt='0.20',
                     preview_fx_floor='1.50', preview_arrival_gap='0.10')
        self.assertEqual(estimate_usdt(Decimal('12'), terms), Decimal('9.96'))
        self.assertEqual(estimate_usdt(Decimal('200'), terms), Decimal('192.80'))
        row = NS(final_amount='8.919', metadata={'bsc_arrival_amount':'9',
            'provider_payload_latest':dict(vesAmount='1500', feeVes='30', netVes='1470'),
            'vexpay':dict(estimated_net='10', onward=dict(amountUsdt='9.1', feeUsdt='0.2'))})
        self.assertEqual(breakdown(row)['abono_menos_estimación_cUSD'], '-1.081')
        row.metadata['bsc_arrival_amount'] = 'NaN'
        self.assertEqual(breakdown(row), {})


    def test_verified_conversion(self):
        from unittest.mock import patch
        from .fio_receipt import conversion
        meta = dict(provider_payload_latest=dict(paymentId='pay'), vexpay=dict(onward=dict(conversionId='conv')))
        receipt = dict(para_cambio_Bs='225', convertido_USDT_antes_del_envío='10')
        with patch('assistant.fio_receipt.cache') as cache:
            cache.get.return_value = dict(id='conv', paymentId='other', sourceCurrency='VES',
                sourceAmountVes='225', targetAmountUsdt='10', rate='22.5', marketRate='22', spreadPercent='2.27')
            conversion(meta, receipt)
            self.assertNotIn('tasa_aplicada_Bs', receipt)
            cache.get.return_value['paymentId'] = 'pay'
            conversion(meta, receipt)
            self.assertEqual(receipt['tasa_aplicada_Bs'], '22.5')
