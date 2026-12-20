from assistant.fio_activity import negotiating, notice_pose
from whatsapp_link import errands
from . import test_errands as fixtures


class FioQuoteTests(fixtures.ErrandBase):
    belt = fixtures.ErrandTests.belt
    propose = fixtures.ErrandTests.propose
    started = fixtures.ErrandTests.started
    deliver = fixtures.ErrandTests.deliver
    reply = fixtures.ErrandTests.reply

    def test_final_discounted_quote(self):
        decide = self.patch('whatsapp_link.errands._decide')
        errand = self.started()
        self.deliver(errand)
        self.assertTrue(negotiating(self.user))
        self.reply(fixtures.AGENCY_A, 'Antes MXN 550, ahora MXN 490', 'FO1')
        decide.return_value = {'accion': 'oferta_final', 'mensaje': '', 'resumen': 'MXN 490'}
        errands.step(errand.pk, fixtures.AGENCY_A)
        errands.finish(errand.pk, 'quiet')
        self.assertFalse(negotiating(self.user))
        summary = next(m for m in self.thread() if (m.metadata or {}).get('notice') == f'whatsapp-errand:{errand.pk}')
        self.assertEqual(notice_pose(summary), 'deal')
