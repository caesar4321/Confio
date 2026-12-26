"""The feature chip (suggestions._feature_chip): one chip for what Confío does for the person, not one more question."""
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from users.models import Account, User

from . import suggestions
from .engine import Viewer, is_tapped_text

NEW = {'HTTP_X_CONFIO_VERSION': '5.4.4'}
OLD = {'HTTP_X_CONFIO_VERSION': '5.4.3'}


def _state(**kw):
    base = dict(personal=True, employee=False, country='AR', funded=True, topup_in_progress=False,
                verification_pending=False, ondo_eligible=True, probe_answered=False)
    base.update(kw)
    return suggestions._State(**base)


class FeatureChipPlacementTests(TestCase):
    def _chips(self, state, feature, meta, asked=()):
        viewer = Viewer(user=None, account=None, account_type='personal', business_id=None, is_business_owner=False,
                        tz=ZoneInfo('UTC'))
        with patch('assistant.suggestions._state', return_value=state), \
                patch('assistant.suggestions._feature_chip', return_value=feature), \
                patch('assistant.suggestions._own_messages', return_value=[]), \
                patch('assistant.suggestions._recently_asked', return_value=set(asked)), \
                patch('assistant.suggestions._top_holding', return_value=None), \
                patch('assistant.suggestions._has_local_rate', return_value=False):
            return [s.id for s in suggestions.build(viewer, 'Home', meta).starters]

    def test_new_desk_after_attention(self):
        home = {'HTTP_X_CONFIO_HOME': 'conversation', **NEW, 'HTTP_X_FIO_DESK': '1'}
        ids = self._chips(_state(topup_in_progress=True), None, home)
        self.assertEqual(ids[:3], ['attention.topup', 'do.day', 'do.reply'])

    def test_in_the_conversation_home_it_comes_right_after_what_needs_attention(self):
        home = {'HTTP_X_CONFIO_HOME': 'conversation', **NEW}
        ids = self._chips(_state(), suggestions.FEATURE_WHATSAPP, home)
        self.assertEqual(ids, ['feature.whatsapp', 'do.send', 'do.invest', 'month.where'])
        # What needs attention still leads, and stays.
        ids = self._chips(_state(topup_in_progress=True, verification_pending=True), suggestions.FEATURE_MAIL, home)
        self.assertEqual(ids, ['attention.topup', 'attention.verification', 'feature.mail', 'do.send'])
        # None to show: the chips are as they were.
        self.assertEqual(len(self._chips(_state(), None, home)), 4)
        # Tapped today: it makes room, like any chip.
        asked = {suggestions._norm(suggestions.FEATURE_WHATSAPP.prompt)}
        self.assertNotIn('feature.whatsapp', self._chips(_state(), suggestions.FEATURE_WHATSAPP, home, asked))

    def test_on_five_tabs_it_comes_right_after_what_needs_attention(self):
        self.assertEqual(self._chips(_state(), suggestions.FEATURE_SHOP, NEW),
                         ['feature.shop', 'do.send', 'do.invest', 'month.where'])
        ids = self._chips(_state(topup_in_progress=True), suggestions.FEATURE_SHOP, NEW)
        self.assertEqual(ids[:2], ['attention.topup', 'feature.shop'])
        self.assertEqual(len(ids), 4)

    def test_every_feature_chip_has_portuguese_and_shopping_is_never_an_order(self):
        for chip in (suggestions.FEATURE_BILLS, suggestions.FEATURE_WHATSAPP, suggestions.FEATURE_MAIL,
                     suggestions.FEATURE_SHOP, suggestions.DO_SEND, suggestions.DO_ABROAD, suggestions.DO_INVEST,
                     suggestions.DO_BOOK, suggestions.DO_TOPUP, suggestions.DO_RECEIVE):
            self.assertIn(chip.text, suggestions.PORTUGUESE)
            self.assertTrue(suggestions._is_chip(suggestions._norm(suggestions.PORTUGUESE[chip.text])))
            self.assertFalse(any(ch.isdigit() or ch == '$' for ch in chip.text))
        # A tapped action chip asks for a flow: never words to pay, send or buy from, in either language.
        for chip in (suggestions.DO_SEND, suggestions.DO_ABROAD, suggestions.DO_INVEST, suggestions.DO_BOOK,
                     suggestions.DO_TOPUP, suggestions.DO_RECEIVE, suggestions.FEATURE_BILLS):
            for words in (chip.text, chip.prompt, suggestions.PORTUGUESE[chip.prompt]):
                self.assertTrue(is_tapped_text(words), words)
        self.assertFalse(is_tapped_text('Quiero enviar dinero a mi mamá'))
        # A business owner gets none of the personal "do" chips.
        self.assertEqual(suggestions._actions(_state(personal=False)), [])
        # A tapped "what can you buy for me" never becomes the goal of a purchase.
        self.assertTrue(is_tapped_text(suggestions.FEATURE_SHOP.prompt))
        self.assertTrue(is_tapped_text(suggestions.PORTUGUESE[suggestions.FEATURE_SHOP.text]))


class FeatureChipChoiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='feat-chip', firebase_uid='uid-feat-chip')
        self.account = Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.viewer = Viewer(user=self.user, account=self.account, account_type='personal', business_id=None,
                             is_business_owner=False, tz=ZoneInfo('UTC'))
        for name, value in (('whatsapp_link.service.enabled', True),
                            ('assistant.connections.overview', None),
                            ('agent_tasks.assistant_tool.ready', False)):
            patcher = patch(name, return_value=value)
            setattr(self, name.rsplit('.', 1)[-1], patcher.start())
            self.addCleanup(patcher.stop)

    def chip(self, meta=NEW, **state):
        return suggestions._feature_chip(self.viewer, _state(**state), meta)

    def test_whatsapp_first_then_mail_then_shopping(self):
        self.assertEqual(self.chip(), suggestions.FEATURE_WHATSAPP)
        from whatsapp_link.models import WhatsAppLink
        WhatsAppLink.objects.create(user=self.user, provider='whatsmeow', state=WhatsAppLink.State.LINKED)
        self.assertIsNone(self.chip())
        self.overview.return_value = {'gmail': 'request'}
        self.assertEqual(self.chip(), suggestions.FEATURE_MAIL)
        self.overview.return_value = {'gmail': 'request', 'gmail_answered': True}   # their "no" holds
        self.assertIsNone(self.chip())
        self.overview.return_value = {'gmail': 'invited', 'gmail_answered': True}   # a place waits on them
        self.assertEqual(self.chip(), suggestions.FEATURE_MAIL)
        self.overview.return_value = {'gmail': 'full'}   # no place to give: no chip for it
        self.assertIsNone(self.chip())
        self.ready.return_value = True
        self.assertEqual(self.chip(), suggestions.FEATURE_SHOP)
        # The store check is given this request's build.
        self.assertEqual(self.ready.call_args[0][0].request_meta, NEW)

    def test_a_failed_link_can_be_tried_again_and_off_means_no_chip(self):
        from whatsapp_link.models import WhatsAppLink
        WhatsAppLink.objects.create(user=self.user, provider='whatsmeow', state=WhatsAppLink.State.FAILED)
        self.assertEqual(self.chip(), suggestions.FEATURE_WHATSAPP)
        self.enabled.return_value = False
        self.assertIsNone(self.chip())

    def test_builds_before_the_connect_screens_get_neither(self):
        self.overview.return_value = {'gmail': 'request'}
        self.assertIsNone(self.chip(meta=OLD))
        self.assertIsNone(self.chip(meta={}))
        self.ready.return_value = True   # shopping keeps its own build check
        self.assertEqual(self.chip(meta=OLD), suggestions.FEATURE_SHOP)

    def test_connected_mail_shows_what_to_pay_only_when_there_is_something(self):
        from .gmail.models import GmailConnection, MailNeed
        now = timezone.now()
        row = GmailConnection.objects.create(user=self.user, email_key='k', consent_version=4, connected_at=now,
                                             next_sync_at=now)
        self.assertEqual(self.chip(), suggestions.FEATURE_WHATSAPP)   # nothing due: the next thing instead
        MailNeed.objects.create(connection=row, source_key='a', kind='delivery', sealed='x')
        self.assertEqual(self.chip(), suggestions.FEATURE_WHATSAPP)
        from datetime import timedelta
        need = MailNeed.objects.create(connection=row, source_key='b', kind='payment', sealed='x')
        with patch('assistant.gmail.config.user_allowed', return_value=True) as allowed:
            self.assertEqual(self.chip(), suggestions.FEATURE_BILLS)
            allowed.return_value = False   # a paused place reads nothing: it is asked nothing
            self.assertEqual(self.chip(), suggestions.FEATURE_WHATSAPP)
            allowed.return_value = True
            for change in ({'dismissed': True}, {'resolved_at': now},
                           {'due_date': timezone.localdate() + timedelta(days=9)},
                           {'due_date': timezone.localdate() - timedelta(days=1)}):
                MailNeed.objects.filter(pk=need.pk).update(**change)
                self.assertEqual(self.chip(), suggestions.FEATURE_WHATSAPP, change)
                MailNeed.objects.filter(pk=need.pk).update(dismissed=False, resolved_at=None, due_date=None)
            MailNeed.objects.filter(pk=need.pk).update(due_date=timezone.localdate() + timedelta(days=3))
            self.assertEqual(self.chip(), suggestions.FEATURE_BILLS)
            MailNeed.objects.filter(pk=need.pk).update(due_date=None, created_at=now - timedelta(days=8))
            self.assertEqual(self.chip(), suggestions.FEATURE_WHATSAPP)   # undated and old: not this week

    def test_never_for_an_employee_or_a_business_and_never_fails_the_screen(self):
        self.assertIsNone(self.chip(employee=True))
        self.assertIsNone(self.chip(personal=False))
        with patch('whatsapp_link.service.allowed', side_effect=RuntimeError('db down')):
            self.ready.return_value = True
            self.assertEqual(self.chip(), suggestions.FEATURE_SHOP)
