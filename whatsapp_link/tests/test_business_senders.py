"""A company's bot never waits for an answer (BCP, Entel Perú to Carlos, 2026-12-03).

The bridge marks the sender: 'api' (a provider or Meta writes for the business), 'app' (a verified business on
the WhatsApp Business app), '' (a person)."""
from django.utils import timezone

from whatsapp_link import service
from whatsapp_link.models import WhatsAppNotice

from .test_service import LinkTestBase


class BusinessSenderTests(LinkTestBase):
    def setUp(self):
        super().setUp()
        self.verdict = {'kind': 'reply', 'summary': 'Pide tus datos'}
        self.patch('whatsapp_link.classify.important', side_effect=lambda rows, **_kw: [dict(self.verdict) for _ in rows])
        self.link, self.sent = self.linked(), 0

    def look(self, business, kind='reply', history=False):
        self.verdict['kind'] = kind
        link, self.sent = self.link, self.sent + 1
        data = {'chat': '51900000002@s.whatsapp.net', 'name': 'BCP', 'phone': '51900000002',
                'text': 'Para continuar indícame tu nombre completo', 'id': f'B{self.sent}',
                'at': int(timezone.now().timestamp()) + 60, 'from_me': False}
        if business is not None:
            data['business'] = business
        if history:
            self.event(link, 'history', messages=[data])
        else:
            self.event(link, 'message', **data)
        service.sync(link.pk)
        return list(WhatsAppNotice.objects.filter(link=link).order_by('-pk')[:1])

    def test_a_bot_is_never_told(self):
        for kind in ('reply', 'payment', 'urgent', 'order'):
            WhatsAppNotice.objects.all().delete()
            self.assertEqual(self.look('api', kind), [], kind)

    def test_a_bot_in_the_history_after_the_link_is_never_told_either(self):
        self.assertEqual(self.look('api', history=True), [])

    def test_the_same_history_from_a_person_is_told(self):  # the control: history after the link is looked at
        self.assertEqual(len(self.look('', history=True)), 1)

    def test_an_unmarked_line_after_a_bots_never_makes_it_a_person(self):
        self.verdict['kind'] = 'reply'
        at = int(timezone.now().timestamp()) + 60
        for msg_id, business in (('X1', 'api'), ('X2', None)):
            data = {'chat': '51900000002@s.whatsapp.net', 'name': 'BCP', 'phone': '51900000002',
                    'text': 'Indícame tu DNI', 'id': msg_id, 'at': at, 'from_me': False}
            if business:
                data['business'] = business
            self.event(self.link, 'message', **data)
        service.sync(self.link.pk)
        self.assertFalse(WhatsAppNotice.objects.filter(link=self.link).exists())

    def test_a_shop_never_waits_for_an_answer(self):
        self.assertEqual(self.look('app', 'reply'), [])

    def test_a_shops_order_and_payment_are_told_marked_for_no_reminder(self):
        # whatsapp_link.followups reads the mark: it settles them when she answers, never reminds (test_followups).
        for kind in ('order', 'payment'):
            [notice] = self.look('app', kind)
            self.assertEqual(notice.kind, kind)
            self.assertEqual(service._unseal(notice.sealed, {}).get('business'), 'app')

    def test_a_person_still_waits_and_is_unmarked(self):
        for business in (None, '', 'something-else'):
            WhatsAppNotice.objects.all().delete()
            [notice] = self.look(business, 'reply')
            self.assertEqual(notice.kind, 'reply', business)
            self.assertEqual(service._unseal(notice.sealed, {}).get('business'), '', business)
