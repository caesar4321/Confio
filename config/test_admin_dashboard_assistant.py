"""The Confío IA dashboard tab (config/admin_dashboard_assistant.py)."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from config import admin_dashboard_assistant as ia
from config.admin_dashboard_sections import Window


class ToolCategoryTests(TestCase):
    def test_tools_and_their_outcomes_map_to_what_was_asked(self):
        for name, expected in (
                ('prepare_payment', 'payment'), ('propose_stock_trade:denied', 'trade'), ('trade:answered', 'trade'),
                ('start_store_task', 'shopping'), ('start_store_task:denied', 'shopping'),
                ('propose_comprar_purchase', 'comprar'), ('propose_smart_account_rule', 'cuenta'),
                ('navigate', 'guide'), ('show_steps', 'guide'), ('escalate_to_human:denied', 'human'),
                ('get_portfolio', 'info'), ('smart_account_rules', 'info'), ('', 'info')):
            self.assertEqual(ia.tool_category(name), expected, name)

    def test_a_tool_entry_is_a_name_or_a_dict(self):
        self.assertEqual(ia.tool_name({'name': 'navigate'}), 'navigate')
        self.assertEqual(ia.tool_name('get_portfolio'), 'get_portfolio')
        self.assertEqual(ia.tool_name(None), '')


class RepeatPayerTests(TestCase):
    def test_only_payers_whose_window_is_up_are_judged(self):
        now = timezone.now()
        d = lambda days: now - timedelta(days=days)  # noqa: E731
        actions = [
            (1, d(60), 'card', None), (1, d(50), 'card', None),     # paid again within 30 days
            (2, d(60), 'card', None), (2, d(20), 'card', None),     # again, but 40 days later: no
            (3, d(45), 'handsoff_trade', None),                     # once
            (4, d(5), 'store', None), (4, d(1), 'card', None),      # too new to judge, already repeated
            (5, d(3), 'card', None),                                # too new, once so far
        ]
        out = ia.repeat_payers(actions, now)
        self.assertEqual((out['payers'], out['mature'], out['repeated']), (5, 3, 1))
        self.assertAlmostEqual(out['pct'], 100 / 3)
        self.assertEqual((out['young'], out['young_repeated']), (2, 1))


class AssistantPivotTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.people = [self.member(f'ia{n}', country) for n, country in enumerate(('BO', 'BO', 'MX', 'VE'))]
        self.staff = self.member('ia-staff', 'BO', is_staff=True)

    def member(self, username, country, **extra):
        user = get_user_model().objects.create_user(username=username, email=f'{username}@example.test',
                                                    password='x', firebase_uid=f'fb-{username}', **extra)
        type(user).objects.filter(pk=user.pk).update(onboarded_at=self.now - timedelta(days=3), country=country)
        return type(user).objects.get(pk=user.pk)

    def turn(self, user, tools=(), modality='TEXT', actions=(), google=Decimal('0')):
        from assistant.models import AssistantTurn
        from inbox.models import SupportConversation
        from users.models import Account
        account, _ = Account.objects.get_or_create(user=user, account_type='personal', account_index=0)
        conversation, _ = SupportConversation.objects.get_or_create(user=user, account=account, status='OPEN')
        return AssistantTurn.objects.create(user=user, conversation=conversation, modality=modality,
                                            tools=list(tools), actions=list(actions), latency_ms=1200,
                                            cost_usd=Decimal('0.002'), google_cost_usd=google)

    def build(self, paid=()):
        with mock.patch.object(ia, 'paid_actions', return_value=list(paid)):
            return ia.assistant_pivot(Window.current())['ia']

    def test_the_funnel_counts_people_and_narrows(self):
        a, b, c, d = self.people
        self.turn(a, ['get_portfolio'])
        self.turn(b, ['navigate'], modality='VOICE_NOTE')
        self.turn(c, ['propose_stock_trade', 'trade:answered'], actions=[{'type': 'relay_trade'}])
        self.turn(d, ['start_store_task:denied'])
        self.turn(self.staff, ['prepare_payment'])              # staff: never counted
        out = self.build(paid=[(c.pk, self.now - timedelta(hours=1), 'handsoff_trade', Decimal('1.02'))])
        self.assertEqual([s['count'] for s in out['funnel']], [4, 4, 2, 1, 1, 0])
        self.assertEqual(out['paid_people_30'], 1)
        self.assertEqual(out['paid_usd_30'], Decimal('1.02'))
        self.assertEqual(out['quality']['voice'], 1)
        self.assertEqual(dict(out['quality']['denied']), {'start_store_task': 1})
        self.assertEqual({r['country']: r['talked'] for r in out['countries']}, {'BO': 2, 'MX': 1, 'VE': 1})
        intents = {r['key']: r['people'] for r in out['intents']}
        self.assertEqual((intents['trade'], intents['shopping'], intents['payment']), (1, 1, 0))
        self.assertEqual(out['cohort']['signups'], 4)
        self.assertEqual(out['cohort']['talked'], 4)

    def test_model_cost_is_split_by_who_bills_it(self):
        a, b, *_ = self.people
        self.turn(a, ['get_portfolio'])                              # an OpenAI turn
        self.turn(b, ['navigate'], google=Decimal('0.0015'))         # a Gemini turn with a luna card pass
        self.turn(self.staff, ['navigate'], google=Decimal('0.002'))  # staff: never counted
        quality = self.build()['quality']
        self.assertEqual(quality['cost'], Decimal('0.004'))
        self.assertEqual(quality['cost_google'], Decimal('0.0015'))
        self.assertEqual(quality['cost_openai'], Decimal('0.0025'))

    def test_writing_tapping_and_only_seeing_are_counted_apart(self):
        # Founder, 2026-12-17: a chip tap is use; the line the app shows by itself is not.
        from assistant.models import AssistantGuideEvent, AssistantTurn
        a, b, c, d = self.people
        self.turn(a, ['get_portfolio'])
        for user, event in ((a, 'accepted'), (b, 'shown'), (b, 'accepted'), (c, 'shown'), (c, 'dismissed'),
                            (self.staff, 'accepted')):
            AssistantGuideEvent.objects.create(user=user, step='verify', stage='verify', event=event)
        line = self.turn(d, google=Decimal('0.001'))              # the app opened: the model worded the guide
        AssistantTurn.objects.filter(pk=line.pk).update(screen=ia.GUIDE_SCREEN, cost_usd=Decimal('0.001'))
        out = self.build()
        self.assertEqual((out['used_30'], out['talked_30'], out['tapped_30']), (2, 1, 2))
        self.assertEqual([r['n30'] for r in out['usage']], [0, 1, 1, 2, 1, 1])
        self.assertEqual([r['n7'] for r in out['usage']], [0, 1, 1, 2, 1, 1])
        self.assertEqual([s['count'] for s in out['funnel']][:2], [2, 1])
        self.assertEqual((out['days'][-1]['used'], out['days'][-1]['people'], out['days'][-1]['tapped']), (2, 1, 2))
        self.assertEqual((out['cohort']['used'], out['cohort']['talked'], out['cohort']['tapped']), (2, 1, 2))
        self.assertEqual((out['quality']['turns'], out['quality']['cost_guide'], out['quality']['cost']),
                         (1, Decimal('0.001'), Decimal('0.003')))
        self.assertEqual(out['retention']['cohorts'][-1]['people'], 1)   # the guide's line is no first message
        from django.template.loader import render_to_string
        html = render_to_string('admin/dash/_assistant.html', {'ia': out})
        self.assertIn('1 wrote · 2 tapped a guide chip', html)

    def test_a_job_for_someone_who_never_wrote_is_no_ask(self):
        # A hands-off job runs by itself; with nobody writing, it must not read as an ask.
        from agent_tasks.models import AgentTask
        person = self.people[0]
        line = self.turn(person)
        type(line).objects.filter(pk=line.pk).update(screen=ia.GUIDE_SCREEN)
        row = (person.pk, 'VE', 'stopped', '', None, None, None, 0, 0)
        with mock.patch.object(AgentTask.objects, 'filter') as tasks:
            tasks.return_value.order_by.return_value.values_list.return_value = [row]
            out = self.build()
        self.assertEqual(out['shopping']['started'], 1)
        self.assertEqual([s['count'] for s in out['funnel']], [0, 0, 0, 0, 0, 0])

    def test_banned_people_are_left_out(self):
        from security.models import UserBan
        a = self.people[0]
        self.turn(a, ['prepare_payment'])
        UserBan.objects.create(user=a, ban_type='permanent', reason='fraud')
        out = self.build()
        self.assertEqual(out['talked_30'], 0)

    def test_a_failed_build_renders_as_unavailable(self):
        with mock.patch.object(ia, '_build', side_effect=RuntimeError('boom')):
            self.assertEqual(ia.assistant_pivot(Window.current()), {'ia': {'unavailable': True}})


class WiderAssistantTests(AssistantPivotTests):
    def test_depth_buckets_people_by_messages(self):
        rows = [(1, None)] * 1 + [(2, None)] * 3 + [(3, None)] * 12
        self.assertEqual([b['people'] for b in ia.depth(rows)], [1, 1, 0, 1, 0])

    def test_retention_and_drilldowns_build(self):
        a, b, *_ = self.people
        self.turn(a, ['prepare_payment'])
        self.turn(b, ['get_portfolio'])
        out = self.build()
        self.assertEqual(len(out['retention']['cohorts']), ia.COHORT_WEEKS)
        self.assertEqual(out['retention']['cohorts'][-1]['people'], 2)     # this week's first messages
        self.assertEqual([r['user_id'] for r in out['recent']['asks']], [a.pk])
        self.assertIn('whatsapp', out['connections'])
        self.assertIn('gmail', out['connections'])


class CuentaPivotTests(TestCase):
    def test_builds_empty_and_fails_soft(self):
        from config import admin_dashboard_cuenta_pivot as cp
        out = cp.cuenta_pivot(Window.current())['sap']
        self.assertEqual(out['accounts'], [])
        self.assertEqual([s['all'] for s in out['funnel']], [0] * len(out['funnel']))
        self.assertIsNone(out['trade_paused'])
        with mock.patch.object(cp, '_build', side_effect=RuntimeError('boom')):
            self.assertEqual(cp.cuenta_pivot(Window.current()), {'sap': {'unavailable': True}})


class ConnectionSplitTests(AssistantPivotTests):
    def test_team_connections_show_apart_from_real_people(self):
        # Founder, 2026-11-25: "I connected both" while the tab said WhatsApp 0 (team left out, unsaid).
        from whatsapp_link.models import WhatsAppLink
        WhatsAppLink.objects.create(user=self.staff, provider='test', state='linked', linked_at=self.now)
        WhatsAppLink.objects.create(user=self.people[0], provider='test', state='linked', linked_at=self.now)
        WhatsAppLink.objects.create(user=self.people[1], provider='test', state='pairing')
        wa = self.build()['connections']['whatsapp']
        self.assertEqual(wa['linked'], {'real': 1, 'team': 1})
        self.assertEqual(wa['linked_30'], {'real': 1, 'team': 1})


class MailboxNumbersTests(AssistantPivotTests):
    def test_active_mailboxes_and_their_mail(self):
        # Founder, 2026-12-20: judge the Confío IA mailbox (and forwarding), not linked Gmail.
        from agent_mail.models import Mail, Mailbox
        real = Mailbox.objects.create(user=self.people[0], local_part='ana.aa11', shown_at=self.now)
        mine = Mailbox.objects.create(user=self.staff, local_part='staff.bb22')
        Mailbox.objects.create(user=self.people[1], local_part='luis.cc33', status='paused', pause_reason='account')
        for n in range(11):
            Mail.objects.create(mailbox=real, key=f'box/1/{n}', digest=f'd{n}', size=1, received_at=self.now,
                                sealed='x', forwarded=n < 9, read_at=self.now if n < 2 else None)
        Mail.objects.create(mailbox=mine, key='box/2/0', digest='e', size=1, received_at=self.now, sealed='x')
        # What Confío IA sent for her is kept in her mailbox too: never counted as received or opened.
        Mail.objects.create(mailbox=real, key='box/1/sent', digest='sent', size=1, received_at=self.now, sealed='x',
                            sent=True, read_at=self.now)
        mb = self.build()['connections']['mailbox']
        self.assertEqual(mb['active'], {'real': 1, 'team': 1})
        self.assertEqual(mb['shown'], {'real': 1, 'team': 0})
        self.assertEqual(mb['receiving_30'], {'real': 1, 'team': 1})
        self.assertEqual(mb['forwarding_30'], {'real': 1, 'team': 0})
        self.assertEqual(mb['busy_30'], {'real': 1, 'team': 0})
        self.assertEqual(mb['mails_30'], {'real': 11, 'team': 1})
        self.assertEqual(mb['forwarded_30'], {'real': 9, 'team': 0})
        self.assertEqual(mb['opened_30'], {'real': 2, 'team': 0})
        self.assertEqual(mb['paused'], {'real': 1, 'team': 0})
