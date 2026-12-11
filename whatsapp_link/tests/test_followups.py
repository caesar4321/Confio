"""Follow-ups for what Confío IA told about WhatsApp and is still open, until the next day (2026-11-26)."""
from datetime import datetime, timedelta, timezone as tz
from unittest import mock

from django.utils import timezone

from inbox.models import SupportMessage
from whatsapp_link import chat, followups, service
from whatsapp_link.models import WhatsAppDraft, WhatsAppInbox, WhatsAppNotice

from .test_service import LinkTestBase

JID = '59170000001@s.whatsapp.net'
TOLD = datetime(2026, 11, 26, 10, tzinfo=tz.utc)  # the person's clock is UTC in these tests, but for the zone test


class FollowupTests(LinkTestBase):
    """2026-12-07: no push on arrival (WhatsApp just notified her); one reminder of a wait 3 hours later, one of a
    date before it, the rest in «Tu día»."""

    def setUp(self):
        super().setUp()
        from users.models import Account
        Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.zone = self.patch('whatsapp_link.followups.zone_of', return_value=tz.utc)
        self.link = self.linked()

    def notice(self, kind='reply', jid=JID, told=TOLD, name='Ana', told_in_chat=True, phone='59170000001',
               business='', waits=None, due_at=None, all_day=False, replies=(), seen_at=None):
        notice = WhatsAppNotice.objects.create(
            link=self.link, source_key=f'k{WhatsAppNotice.objects.count()}', kind=kind, notified_at=told,
            told_at=told if told_in_chat else None,
            waits=(kind in ('reply', 'urgent') and not business) if waits is None else waits, business=bool(business),
            due_at=due_at, due_all_day=all_day, seen_at=seen_at,
            sealed=service._seal({'chat': name, 'jid': jid, 'phone': phone, 'preview': '¿Vienes el sábado?',
                                  'at': int(told.timestamp()) - 60, 'business': business, 'replies': list(replies)}))
        WhatsAppNotice.objects.filter(pk=notice.pk).update(created_at=told)
        notice.refresh_from_db()
        return notice

    def posts(self, tag='whatsapp-followup:'):
        return list(SupportMessage.objects.filter(conversation__user=self.user, metadata__notice__startswith=tag)
                    .order_by('pk'))

    # ---------------------------------------------------------------- a wait: once, 3 hours later

    def test_three_hours_later_once_then_never(self):
        self.notice()
        self.assertEqual(followups.run(TOLD + timedelta(hours=2, minutes=59)), 0)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)
        self.assertEqual(followups.run(TOLD + timedelta(hours=4)), 0)
        self.assertEqual(followups.run(TOLD + timedelta(hours=22)), 0)  # the next morning is «Tu día»'s
        [post] = self.posts()
        self.assertIn('«Ana» sigue esperando tu respuesta (te escribió hace 3 h):', post.body)
        self.assertEqual(self.pushes.call_count, 1)
        # A reminder that says how long and what about, never a new message.
        self.assertEqual(self.pushes.call_args.kwargs['title'], 'Pendiente · WhatsApp')
        self.assertEqual(self.pushes.call_args.args[1],
                         'Ana te escribió hace 3 h y espera tu respuesta: «¿Vienes el sábado?»')

    def test_the_replies_it_was_told_with_come_again(self):
        notice = self.notice(replies=['Sí, ahí estaré', 'Te confirmo mañana'])
        followups.run(TOLD + timedelta(hours=3))
        [post] = self.posts()
        self.assertEqual(post.metadata['actions'], [
            {'type': 'whatsapp_reply', 'target': str(notice.pk), 'label': 'Sí, ahí estaré'},
            {'type': 'whatsapp_reply', 'target': str(notice.pk), 'label': 'Te confirmo mañana'},
            {'type': 'whatsapp_other', 'target': str(notice.pk), 'label': 'Otro…'}])
        self.assertTrue(post.metadata['whatsapp'])

    def test_whether_she_read_it_on_her_phone(self):
        self.notice(seen_at=TOLD + timedelta(minutes=5))
        followups.run(TOLD + timedelta(hours=3))
        self.assertIn('(lo leíste)', self.pushes.call_args.args[1])
        self.assertIn('lo leíste en tu teléfono', self.posts()[0].body)

    def test_not_opened_only_when_her_phone_tells_us_of_reads(self):
        self.notice()
        followups.run(TOLD + timedelta(hours=3))
        self.assertNotIn('abriste', self.pushes.call_args.args[1])  # no read receipts known: nothing said
        WhatsAppNotice.objects.all().delete()
        SupportMessage.objects.all().delete()
        self.notice(jid='5918@s.whatsapp.net', phone='5918')
        service._read(self.link, {'chat': '5917@s.whatsapp.net', 'at': int(TOLD.timestamp())})  # another chat read
        followups.run(TOLD + timedelta(hours=3))
        self.assertIn('(aún no lo abriste)', self.pushes.call_args.args[1])
        self.assertIn('todavía no lo abriste', self.posts()[0].body)

    def test_many_waiting_are_one_message_and_one_push(self):
        for i in range(6):
            self.notice(jid=f'5917000000{i}@s.whatsapp.net', name=f'P{i}', phone=f'5917000000{i}')
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)
        [post] = self.posts()
        self.assertTrue(post.body.startswith('Siguen esperando tu respuesta en WhatsApp:'))
        self.assertEqual(post.body.count('• '), 3)
        self.assertEqual(WhatsAppNotice.objects.filter(followups=1).count(), 3)  # only the named are claimed
        self.assertEqual(self.pushes.call_count, 1)
        self.assertEqual(self.pushes.call_args.args[1], 'P0, P1 y 1 más esperan tu respuesta.')
        # The other three come in the next one, named: never a burst.
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=5)), 1)
        self.assertEqual(WhatsAppNotice.objects.filter(followups=1).count(), 6)

    def test_at_most_two_reminders_of_waits_a_day(self):
        for minutes in (0, 10, 20):
            self.notice(told=TOLD + timedelta(minutes=minutes), jid=f'59171{minutes}@s.whatsapp.net',
                        phone=f'59171{minutes}')
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=10)), 1)
        # Posts carry the real clock: put them on the day they were made, or "today" is whenever this runs.
        SupportMessage.objects.filter(metadata__notice__startswith='whatsapp-followup:').update(
            created_at=TOLD + timedelta(hours=3))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=20)), 0)  # the third: «Tu día» tells it

    def test_never_at_night_and_the_morning_is_tu_dia(self):
        late = self.notice(told=datetime(2026, 11, 26, 20, tzinfo=tz.utc))
        self.assertEqual(followups.run(datetime(2026, 11, 26, 23, tzinfo=tz.utc)), 0)
        self.assertEqual(followups.run(datetime(2026, 11, 27, 7, tzinfo=tz.utc)), 0)
        self.assertEqual(self.pushes.call_count, 0)
        late.refresh_from_db()
        self.assertEqual(late.followups, 0)

    def test_one_told_in_the_small_hours_is_tu_dias(self):
        self.notice(told=datetime(2026, 11, 26, 2, tzinfo=tz.utc))
        self.assertEqual(followups.run(datetime(2026, 11, 26, 7, tzinfo=tz.utc)), 0)
        self.pushes.assert_not_called()

    def test_her_own_clock_decides(self):
        from users.models import User
        from assistant.gmail.followups import zone_of
        User.objects.filter(pk=self.user.pk).update(country='VE')
        self.user.refresh_from_db()
        self.assertEqual(str(zone_of(self.user)), 'America/Caracas')
        self.zone.return_value = zone_of(self.user)
        self.notice(told=datetime(2026, 11, 27, 0, tzinfo=tz.utc))  # 20:00 in Caracas
        self.assertEqual(followups.run(datetime(2026, 11, 27, 3, tzinfo=tz.utc)), 0)  # 23:00 there
        self.notice(told=datetime(2026, 11, 26, 18, tzinfo=tz.utc), jid='5915@s.whatsapp.net')  # 14:00 there
        self.assertEqual(followups.run(datetime(2026, 11, 26, 21, tzinfo=tz.utc)), 1)  # 17:00 there, 21 UTC

    def test_only_what_waits_for_her_and_was_told(self):
        self.notice(kind='delivery')
        self.notice(kind='order', jid='591700000022@s.whatsapp.net')
        self.notice(jid='5913@s.whatsapp.net', told_in_chat=False)  # before this build, or its post failed
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)

    def test_any_kind_that_waits_is_reminded(self):
        self.notice(kind='appointment', waits=True)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_tell_marks_it_told(self):
        notice = self.notice(told_in_chat=False)
        chat.tell(self.link, notice, [])
        notice.refresh_from_db()
        self.assertIsNotNone(notice.told_at)

    def test_her_reply_after_it_settles_it(self):
        notice = self.notice()
        WhatsAppInbox.objects.create(link=self.link, source_key='mine', chat_key=service._chat_key(self.link, JID),
                                     from_me=True, sealed=service._seal({'text': 'sí'}))
        WhatsAppInbox.objects.filter(source_key='mine').update(created_at=TOLD + timedelta(hours=1))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.resolved_at)

    def answered_event(self, at, **data):
        service._on_event({'link': str(self.link.pk), 'grant': str(self.link.grant), 'kind': 'answered',
                           'data': {'at': int(at.timestamp()), **data}})

    def test_a_voice_note_sticker_or_reaction_of_hers_settles_it(self):
        # 2026-12-11: answered chats (a voice note, a sticker, a 👍) were reminded as still waiting.
        notice = self.notice()
        self.answered_event(TOLD + timedelta(hours=1), chat=JID)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        self.assertEqual(self.posts(), [])
        self.pushes.assert_not_called()
        notice.refresh_from_db()
        self.assertIsNotNone(notice.resolved_at)

    def test_her_answer_by_the_lid_settles_a_notice_kept_under_the_lid(self):
        # The contact's messages kept under the LID, her answer named by the number with the LID alongside.
        notice = self.notice(jid='123456@lid', phone='')
        self.answered_event(TOLD + timedelta(hours=1), chat=JID, lid='123456@lid')
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.resolved_at)

    def test_her_text_by_the_lid_settles_it_too(self):
        notice = self.notice(jid='123456@lid', phone='')
        service._on_event({'link': str(self.link.pk), 'grant': str(self.link.grant), 'kind': 'message', 'data': {
            'chat': JID, 'lid': '123456@lid', 'id': 'M1', 'text': 'ya te mando', 'from_me': True,
            'at': int((TOLD + timedelta(hours=1)).timestamp())}})
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.resolved_at)

    def test_her_answer_that_comes_with_history_settles_it(self):
        notice = self.notice()
        self.link.linked_at = TOLD - timedelta(days=1)
        self.link.save(update_fields=['linked_at'])
        service._on_event({'link': str(self.link.pk), 'grant': str(self.link.grant), 'kind': 'history', 'data': {
            'messages': [{'answered': True, 'chat': JID, 'at': int((TOLD + timedelta(hours=1)).timestamp())}]}})
        self.assertFalse(WhatsAppInbox.objects.filter(link=self.link).exists())  # only when, nothing kept
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.resolved_at)

    def test_an_answer_before_it_another_chat_or_garbage_does_not(self):
        self.notice()
        self.answered_event(TOLD - timedelta(hours=1), chat=JID)  # before the message
        self.answered_event(TOLD + timedelta(hours=1), chat='5919@s.whatsapp.net')  # another chat
        for at in (float('nan'), -5, 'x', True):
            service._answered(self.link, {'chat': JID, 'at': at})
        service._on_event({'link': str(self.link.pk), 'grant': '00000000-0000-4000-8000-000000000000',
                           'kind': 'answered', 'data': {'chat': JID, 'at': int((TOLD + timedelta(hours=1)).timestamp())}})
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_a_business_is_never_reminded_but_still_settles(self):
        # A shop's payment (Carlos's BCP and Entel Perú bots never get a notice at all, service._store).
        notice = self.notice(kind='payment', business='app')
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        self.assertEqual(self.posts(), [])
        notice.refresh_from_db()
        self.assertEqual((notice.followups, notice.resolved_at), (0, None))
        WhatsAppInbox.objects.create(link=self.link, source_key='paid', chat_key=service._chat_key(self.link, JID),
                                     from_me=True, sealed=service._seal({'text': 'listo, pagado'}))
        WhatsAppInbox.objects.filter(source_key='paid').update(created_at=TOLD + timedelta(hours=5))
        self.assertEqual(followups.run(TOLD + timedelta(hours=6)), 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.resolved_at)  # «Tu día» no longer lists it as pending

    def test_a_wait_past_its_reminder_still_settles(self):
        notice = self.notice()
        followups.run(TOLD + timedelta(hours=3))
        WhatsAppInbox.objects.create(link=self.link, source_key='late', chat_key=service._chat_key(self.link, JID),
                                     from_me=True, sealed=service._seal({'text': 'sí'}))
        WhatsAppInbox.objects.filter(source_key='late').update(created_at=TOLD + timedelta(hours=9))
        self.assertEqual(followups.run(TOLD + timedelta(hours=10)), 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.resolved_at)

    def test_a_business_alone_takes_no_place_and_is_checked_hourly(self):
        self.notice(kind='payment', business='app')
        with mock.patch('whatsapp_link.followups._person') as person, \
                mock.patch('whatsapp_link.followups.answered', return_value=False) as answered:
            followups.run(TOLD + timedelta(hours=3))
            followups.run(TOLD + timedelta(hours=3, minutes=10))  # the same hour: not checked again
            followups.run(TOLD + timedelta(hours=4))
        person.assert_not_called()
        self.assertEqual(answered.call_count, 2)

    def test_a_failed_check_never_holds_her_reminders(self):
        self.notice(kind='payment', business='app', jid='51900000001@s.whatsapp.net')
        self.notice()
        with mock.patch('whatsapp_link.followups._settle', side_effect=RuntimeError('cache down')):
            self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_a_business_beside_a_person_leaves_the_person_reminded(self):
        self.notice(kind='payment', business='app', jid='51900000001@s.whatsapp.net')
        self.notice()
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)
        [post] = self.posts()
        self.assertEqual(post.body.count('Ana'), 1)

    def test_her_message_before_it_does_not(self):
        self.notice()
        WhatsAppInbox.objects.create(link=self.link, source_key='before', chat_key=service._chat_key(self.link, JID),
                                     from_me=True, sealed=service._seal({'text': 'hola'}))
        WhatsAppInbox.objects.filter(source_key='before').update(created_at=TOLD - timedelta(hours=1))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def draft(self, status, sending_at=TOLD + timedelta(hours=1), **fields):
        return WhatsAppDraft.objects.create(link=self.link, status=status, sealed=service._seal({'body': 'sí', **fields}),
                                            expires_at=TOLD + timedelta(days=1), sending_at=sending_at)

    def test_a_reply_sent_before_the_message_does_not_settle_it(self):
        self.notice()
        self.draft(WhatsAppDraft.Status.SENT, sending_at=TOLD - timedelta(hours=2), jid=JID)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_her_messages_are_judged_by_their_own_time(self):
        self.notice()
        key = service._chat_key(self.link, JID)
        # Arrived late (history), but written before the message: not an answer.
        WhatsAppInbox.objects.create(link=self.link, source_key='old', chat_key=key, from_me=True,
                                     sealed=service._seal({'text': 'hola', 'at': int(TOLD.timestamp()) - 3600}))
        WhatsAppInbox.objects.filter(source_key='old').update(created_at=TOLD + timedelta(hours=1))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_a_sent_reply_settles_it_by_chat_or_by_number(self):
        for fields in ({'jid': JID}, {'phone': '59170000001'}):
            WhatsAppNotice.objects.all().delete()
            WhatsAppDraft.objects.all().delete()
            notice = self.notice()
            self.draft(WhatsAppDraft.Status.SENT, **fields)
            self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0, fields)
            notice.refresh_from_db()
            self.assertIsNotNone(notice.resolved_at)

    def test_one_still_sending_does_not(self):
        self.notice()
        self.draft(WhatsAppDraft.Status.SENDING, jid=JID)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_a_newer_message_of_the_chat_carries_the_reminder(self):
        older = self.notice()
        self.notice(told=TOLD + timedelta(minutes=30))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=30)), 1)
        older.refresh_from_db()
        self.assertIsNotNone(older.resolved_at)
        self.assertEqual(self.pushes.call_count, 1)

    def test_two_sweeps_never_post_it_twice(self):
        notice = self.notice()
        stale = WhatsAppNotice.objects.select_related('link__user').get(pk=notice.pk)
        now = TOLD + timedelta(hours=3)
        self.assertEqual(followups._person(self.link, (tz.utc, 'wait', [notice]), now), 1)
        self.assertEqual(followups._person(self.link, (tz.utc, 'wait', [stale]), now), 0)
        self.assertEqual(len(self.posts()), 1)

    def test_unlinking_erases_reminders_too(self):
        self.notice()
        self.notice(kind='appointment', jid='5912@s.whatsapp.net', due_at=TOLD + timedelta(hours=5))
        followups.run(TOLD + timedelta(hours=3))
        followups.run(TOLD + timedelta(hours=3, minutes=5))
        self.assertEqual((len(self.posts()), len(self.posts('whatsapp-due:'))), (1, 1))
        chat.erase(self.user)
        self.assertEqual((self.posts(), self.posts('whatsapp-due:')), ([], []))

    def test_never_for_a_link_gone(self):
        self.notice()
        self.link.state = self.link.State.GONE
        self.link.save()
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)

    def test_what_is_not_due_takes_no_place(self):
        from users.models import Account, User
        other = User.objects.create(username='wa_waiting', firebase_uid='wa-waiting')
        Account.objects.create(user=other, account_type='personal', account_index=0)
        early = self.linked(user=other, phone_key=service.phone_key('59179999999'))
        for i in range(3):  # already reminded: sorted first, never due again
            WhatsAppNotice.objects.create(link=early, source_key=f'w{i}', kind='reply', told_at=TOLD - timedelta(hours=6),
                                          waits=True, followups=1, followed_at=TOLD - timedelta(hours=2),
                                          sealed=service._seal({'chat': 'X', 'jid': f'5{i}@s.whatsapp.net'}))
        self.notice()
        self.patch('whatsapp_link.followups.PER_RUN', new=1)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_a_post_that_does_not_happen_releases_the_claim(self):
        notice = self.notice()
        with mock.patch.object(chat, 'follow_up', return_value=None):
            self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        notice.refresh_from_db()
        self.assertEqual((notice.followups, notice.followed_at), (0, None))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=5)), 1)

    def test_a_dismissed_one_is_never_claimed(self):
        notice = self.notice()
        stale = WhatsAppNotice.objects.select_related('link__user').get(pk=notice.pk)
        WhatsAppNotice.objects.filter(pk=notice.pk).update(dismissed=True)
        self.assertEqual(followups._person(self.link, (tz.utc, 'wait', [stale]), TOLD + timedelta(hours=3)), 0)

    def test_an_untold_newer_message_does_not_settle_it(self):
        older = self.notice()
        self.notice(told=TOLD + timedelta(minutes=30), told_in_chat=False)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)
        older.refresh_from_db()
        self.assertIsNone(older.resolved_at)

    # ---------------------------------------------------------------- a date: once, before it

    def test_an_appointment_two_hours_before(self):
        self.notice(kind='appointment', waits=False, due_at=TOLD + timedelta(hours=5))  # 15:00
        self.assertEqual(followups.run(TOLD + timedelta(hours=2, minutes=59)), 0)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)  # 13:00
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=30)), 0)
        [post] = self.posts('whatsapp-due:')
        self.assertTrue(post.body.startswith('Te recuerdo: tu cita con «Ana» es hoy a las 15:00.'))
        self.assertEqual(self.pushes.call_args.kwargs['title'], 'Recordatorio · WhatsApp')
        self.assertEqual(self.pushes.call_args.args[1], 'Tu cita con Ana es hoy a las 15:00: «¿Vienes el sábado?»')

    def test_an_early_one_the_evening_before(self):
        self.notice(kind='appointment', waits=False, due_at=datetime(2026, 11, 27, 8, tzinfo=tz.utc))
        self.assertEqual(followups.run(datetime(2026, 11, 26, 19, 59, tzinfo=tz.utc)), 0)
        self.assertEqual(followups.run(datetime(2026, 11, 26, 20, tzinfo=tz.utc)), 1)
        self.assertIn('es mañana a las 08:00', self.posts('whatsapp-due:')[0].body)

    def test_never_right_after_it_was_told(self):
        self.notice(kind='appointment', waits=False, due_at=TOLD + timedelta(hours=1))
        for minutes in (10, 40, 50):
            self.assertEqual(followups.run(TOLD + timedelta(minutes=minutes)), 0)

    def test_a_day_without_an_hour_after_tu_dia(self):
        due = datetime(2026, 11, 27, 12, tzinfo=tz.utc)
        self.notice(kind='delivery', waits=False, due_at=due, all_day=True)
        self.assertEqual(followups.run(datetime(2026, 11, 27, 9, tzinfo=tz.utc)), 0)  # «Tu día»'s morning
        self.assertEqual(followups.run(datetime(2026, 11, 27, 11, tzinfo=tz.utc)), 1)
        self.assertIn('la entrega de «Ana» es hoy.', self.posts('whatsapp-due:')[0].body)

    def test_a_day_without_an_hour_told_that_morning_comes_in_the_afternoon(self):
        self.notice(kind='delivery', waits=False, told=datetime(2026, 11, 27, 12, tzinfo=tz.utc),
                    due_at=datetime(2026, 11, 27, 12, tzinfo=tz.utc), all_day=True)
        self.assertEqual(followups.run(datetime(2026, 11, 27, 14, tzinfo=tz.utc)), 0)  # told 2 h ago
        self.assertEqual(followups.run(datetime(2026, 11, 27, 15, tzinfo=tz.utc)), 1)

    def test_a_late_one_whose_lead_leaves_no_daytime_comes_at_eight(self):
        self.notice(kind='appointment', waits=False, due_at=datetime(2026, 11, 26, 23, 45, tzinfo=tz.utc))
        self.assertEqual(followups.run(datetime(2026, 11, 26, 19, 59, tzinfo=tz.utc)), 0)
        self.assertEqual(followups.run(datetime(2026, 11, 26, 20, tzinfo=tz.utc)), 1)

    def test_tu_dia_after_it_was_told_is_its_reminder(self):
        from assistant.daily_brief import tag_for
        from inbox.models import SupportConversation
        notice = self.notice(kind='delivery', waits=False, due_at=datetime(2026, 11, 27, 12, tzinfo=tz.utc),
                             all_day=True)
        chat._post(self.user, 'Tu día', tag_for(datetime(2026, 11, 27).date()))
        SupportMessage.objects.filter(metadata__notice=tag_for(datetime(2026, 11, 27).date())).update(
            created_at=datetime(2026, 11, 27, 8, 30, tzinfo=tz.utc))
        self.assertTrue(SupportConversation.objects.filter(user=self.user).exists())
        self.assertEqual(followups.run(datetime(2026, 11, 27, 11, tzinfo=tz.utc)), 0)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.reminded_at)

    def test_a_newer_look_at_the_chat_decides_its_date(self):
        old = self.notice(kind='appointment', waits=False, due_at=TOLD + timedelta(hours=5))
        self.notice(kind='appointment', waits=False, told=TOLD + timedelta(hours=1))  # «se cancela»: no date
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        old.refresh_from_db()
        self.assertIsNotNone(old.reminded_at)

    def test_a_date_first_then_the_wait(self):
        self.notice(kind='appointment', waits=True, due_at=TOLD + timedelta(hours=5))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)
        self.assertEqual(len(self.posts('whatsapp-due:')), 1)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=5)), 1)
        self.assertEqual(len(self.posts()), 1)

    def test_a_shop_s_delivery_date_is_reminded(self):
        self.notice(kind='delivery', business='app', due_at=TOLD + timedelta(hours=5))
        self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 1)

    def test_tu_dia_lists_what_is_coming_however_old(self):
        from assistant.daily_brief import _whatsapp_items
        self.notice(kind='appointment', waits=False, told=TOLD - timedelta(days=10), due_at=TOLD + timedelta(hours=5))
        self.notice(jid='5912@s.whatsapp.net', phone='5912', seen_at=TOLD)
        coming, waiting = _whatsapp_items(self.link, TOLD + timedelta(minutes=1))
        self.assertEqual((coming['cuando'], coming['espera_respuesta']), ('hoy a las 15:00', False))
        self.assertEqual((waiting['cuando'], waiting['espera_respuesta']), (None, True))

    def test_a_date_moved_meanwhile_is_not_claimed(self):
        notice = self.notice(kind='appointment', waits=False, due_at=TOLD + timedelta(hours=5))
        stale = WhatsAppNotice.objects.select_related('link__user').get(pk=notice.pk)
        WhatsAppNotice.objects.filter(pk=notice.pk).update(due_at=None)
        self.assertEqual(followups._person(self.link, (tz.utc, 'due', [stale]), TOLD + timedelta(hours=3)), 0)
        self.assertEqual(self.posts('whatsapp-due:'), [])

    def test_a_date_post_that_does_not_happen_releases_it(self):
        notice = self.notice(kind='appointment', waits=False, due_at=TOLD + timedelta(hours=5))
        with mock.patch.object(chat, 'remind', return_value=None):
            self.assertEqual(followups.run(TOLD + timedelta(hours=3)), 0)
        notice.refresh_from_db()
        self.assertIsNone(notice.reminded_at)
        self.assertEqual(followups.run(TOLD + timedelta(hours=3, minutes=5)), 1)


class ArrivalTests(LinkTestBase):
    """What a look stores, and the only push on arrival: something urgent."""

    def setUp(self):
        super().setUp()
        from users.models import Account
        Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.patch('whatsapp_link.followups.zone_of', return_value=tz.utc)
        self.link = self.linked()

    def look(self, verdict, text='¿Nos vemos mañana a las 5?'):
        self.patch('whatsapp_link.classify.important', side_effect=lambda rows, today='': [dict(verdict) for _ in rows])
        at = int(timezone.now().timestamp()) - 60
        self.message(self.link, text=text, at=at, msg_id=f'M{WhatsAppInbox.objects.count()}')
        service.sync(self.link.pk)
        return WhatsAppNotice.objects.filter(link=self.link).order_by('-pk').first(), at

    def test_no_push_on_arrival_but_told_in_the_chat(self):
        notice, at = self.look({'kind': 'appointment', 'summary': 's', 'replies': ['Sí'], 'waits': True,
                                'when': (timezone.now() + timedelta(days=1)).strftime('%Y-%m-%dT17:00')})
        self.pushes.assert_not_called()
        self.assertIsNotNone(notice.told_at)
        self.assertTrue(notice.waits)
        self.assertEqual(notice.due_at.hour, 17)
        self.assertFalse(notice.due_all_day)
        data = service._unseal(notice.sealed, {})
        self.assertEqual((data['at'], data['replies']), (at, ['Sí']))

    def test_urgent_is_pushed_now(self):
        self.look({'kind': 'urgent', 'summary': 's', 'replies': [], 'waits': True, 'when': ''},
                  text='Mamá está en el hospital, llámame')
        self.pushes.assert_called_once()

    def test_urgent_that_grows_an_open_post_is_still_pushed(self):
        self.look({'kind': 'reply', 'summary': 's', 'replies': [], 'waits': True, 'when': ''}, text='Hola')
        self.pushes.assert_not_called()
        self.look({'kind': 'urgent', 'summary': 's', 'replies': [], 'waits': True, 'when': ''},
                  text='Llámame ya, es urgente, estoy en el hospital')
        self.pushes.assert_called_once()

    def test_a_read_before_the_look_marks_it_seen(self):
        service._on_event({'link': str(self.link.pk), 'grant': str(self.link.grant), 'kind': 'read',
                           'data': {'chat': JID, 'at': int(timezone.now().timestamp())}})
        notice, _at = self.look({'kind': 'reply', 'summary': 's', 'replies': [], 'waits': True, 'when': ''})
        self.assertIsNotNone(notice.seen_at)

    def test_a_read_after_marks_it_seen(self):
        notice, _at = self.look({'kind': 'reply', 'summary': 's', 'replies': [], 'waits': True, 'when': ''})
        self.assertIsNone(notice.seen_at)
        service._on_event({'link': str(self.link.pk), 'grant': str(self.link.grant), 'kind': 'read',
                           'data': {'chat': '5919@s.whatsapp.net', 'at': int(timezone.now().timestamp())}})
        notice.refresh_from_db()
        self.assertIsNone(notice.seen_at)  # another chat
        service._on_event({'link': str(self.link.pk), 'grant': str(self.link.grant), 'kind': 'read',
                           'data': {'chat': JID, 'at': int(timezone.now().timestamp())}})
        notice.refresh_from_db()
        self.assertIsNotNone(notice.seen_at)
        self.assertTrue(service.reads_known(self.link))

    def test_a_read_by_lid_and_garbage(self):
        notice, _at = self.look({'kind': 'reply', 'summary': 's', 'replies': [], 'waits': True, 'when': ''})
        for at in (float('nan'), -5, 'x', True):
            service._read(self.link, {'chat': JID, 'at': at})
        notice.refresh_from_db()
        self.assertIsNone(notice.seen_at)
        WhatsAppNotice.objects.filter(pk=notice.pk).update(sealed=service._seal(
            {**service._unseal(notice.sealed, {}), 'jid': '123@lid'}))
        service._read(self.link, {'lid': '123@lid', 'at': int(timezone.now().timestamp())})
        notice.refresh_from_db()
        self.assertIsNotNone(notice.seen_at)

    def test_the_newest_look_at_a_chat_decides_its_date(self):
        from assistant.daily_brief import _whatsapp_items
        tomorrow = (timezone.now() + timedelta(days=1)).strftime('%Y-%m-%dT10:00')
        old, _at = self.look({'kind': 'appointment', 'summary': 's', 'replies': [], 'waits': False, 'when': tomorrow})
        self.assertIsNotNone(old.due_at)
        new, _at = self.look({'kind': 'appointment', 'summary': 's', 'replies': [], 'waits': False, 'when': ''},
                             text='Se cancela lo de mañana')
        old.refresh_from_db()
        self.assertIsNone(old.due_at)
        self.assertEqual([item['cuando'] for item in _whatsapp_items(self.link, timezone.now())], [None, None])

    def test_a_date_confirmed_again_is_not_reminded_twice(self):
        when = (timezone.now() + timedelta(hours=3)).replace(second=0, microsecond=0)
        verdict = {'kind': 'appointment', 'summary': 's', 'replies': [], 'waits': False,
                   'when': when.astimezone(tz.utc).strftime('%Y-%m-%dT%H:%M')}
        first, _at = self.look(verdict)
        WhatsAppNotice.objects.filter(pk=first.pk).update(reminded_at=timezone.now())
        second, _at = self.look(verdict, text='Confirmado, nos vemos')
        self.assertIsNotNone(second.reminded_at)
        self.assertEqual(second.due_at, when)

    def test_a_read_of_another_pairing_does_nothing(self):
        notice, _at = self.look({'kind': 'reply', 'summary': 's', 'replies': [], 'waits': True, 'when': ''})
        service._on_event({'link': str(self.link.pk), 'grant': '00000000-0000-4000-8000-000000000000', 'kind': 'read',
                           'data': {'chat': JID, 'at': int(timezone.now().timestamp())}})
        notice.refresh_from_db()
        self.assertIsNone(notice.seen_at)

    def test_a_business_never_waits(self):
        notice, _at = self.look({'kind': 'payment', 'summary': 's', 'replies': [], 'waits': True, 'when': ''})
        self.assertTrue(notice.waits)  # a person's
        WhatsAppNotice.objects.all().delete()
        self.patch('whatsapp_link.service._business', return_value='app')
        notice, _at = self.look({'kind': 'payment', 'summary': 's', 'replies': [], 'waits': True, 'when': ''},
                                text='Su pago vence mañana')
        self.assertFalse(notice.waits)


class DueTests(LinkTestBase):
    def test_her_clock_and_only_a_real_date(self):
        from zoneinfo import ZoneInfo
        from whatsapp_link.classify import due
        lima = ZoneInfo('America/Lima')
        now = datetime(2026, 12, 7, 15, tzinfo=tz.utc)  # 10:00 in Lima
        when, all_day = due('2026-12-08T17:00', lima, now)
        self.assertEqual((when.astimezone(tz.utc), all_day), (datetime(2026, 12, 8, 22, tzinfo=tz.utc), False))
        when, all_day = due('2026-12-09', lima, now)
        self.assertEqual((when.astimezone(lima).date().isoformat(), all_day), ('2026-12-09', True))
        for bad in ('', 'mañana', '2026-13-01', '2025-12-08T10:00', '2027-06-01', '2026-12-08T25:00'):
            self.assertEqual(due(bad, lima, now), (None, False), bad)


class MergeTests(LinkTestBase):
    """A chat that writes again before she answered: one post and one push, not two (2026-11-26, Luis)."""

    def setUp(self):
        super().setUp()
        from users.models import Account
        Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.link = self.linked()

    def tell(self, preview, minutes_after=0):
        notice = WhatsAppNotice.objects.create(
            link=self.link, source_key=f'm{WhatsAppNotice.objects.count()}', kind='reply',
            notified_at=timezone.now(),
            sealed=service._seal({'chat': 'Alejandro', 'jid': JID, 'phone': '59170000001', 'preview': preview,
                                  'at': int(timezone.now().timestamp())}))
        return notice, chat.tell(self.link, notice, ['Ya te lo paso'])

    def notice_posts(self):
        return list(SupportMessage.objects.filter(conversation__user=self.user,
                                                  metadata__notice__startswith='whatsapp-notice:').order_by('pk'))

    def test_a_second_message_grows_the_open_post(self):
        first, merged_first = self.tell('Háblame que necesitas para hoy')
        second, merged = self.tell('Pásame el pedido xfavor')
        self.assertFalse(merged_first)
        self.assertTrue(merged)
        [post] = self.notice_posts()
        self.assertIn('«Háblame que necesitas para hoy»\n«Pásame el pedido xfavor»', post.body)
        self.assertEqual(post.metadata['notice'], f'whatsapp-notice:{second.pk}')
        self.assertEqual({a['target'] for a in post.metadata['actions']}, {str(second.pk)})
        second.refresh_from_db()
        self.assertIsNotNone(second.told_at)
        # The card draws the notice's words: both are there.
        self.assertIn('Háblame', service._unseal(second.sealed, {})['preview'])
        # The first one is settled by the newer one: never followed up twice.
        self.assertTrue(followups.answered(self.link, first, service._unseal(first.sealed, {})))

    def test_not_after_she_wrote_in_between(self):
        self.tell('Háblame que necesitas para hoy')
        from assistant.service import lock_user  # noqa: F401 - the conversation exists already
        conversation = self.notice_posts()[0].conversation
        SupportMessage.objects.create(conversation=conversation, sender_type='USER', message_type='TEXT', body='ok')
        _notice, merged = self.tell('Pásame el pedido xfavor')
        self.assertFalse(merged)
        self.assertEqual(len(self.notice_posts()), 2)

    def test_not_after_she_answered_on_whatsapp(self):
        first, _ = self.tell('Háblame que necesitas para hoy')
        WhatsAppInbox.objects.create(link=self.link, source_key='mine2', chat_key=service._chat_key(self.link, JID),
                                     from_me=True, sealed=service._seal({'text': 'ya voy',
                                                                         'at': int(timezone.now().timestamp()) + 5}))
        _notice, merged = self.tell('Pásame el pedido xfavor')
        self.assertFalse(merged)

    def test_not_once_she_has_seen_it(self):
        from inbox.models import SupportConversationState
        self.tell('Háblame que necesitas para hoy')
        conversation = self.notice_posts()[0].conversation
        SupportConversationState.objects.create(conversation=conversation, user=self.user,
                                                last_seen_at=timezone.now())
        _notice, merged = self.tell('Pásame el pedido xfavor')
        self.assertFalse(merged)
        self.assertEqual(len(self.notice_posts()), 2)

    def test_not_when_old(self):
        self.tell('Háblame que necesitas para hoy')
        SupportMessage.objects.filter(pk=self.notice_posts()[0].pk).update(
            created_at=timezone.now() - timedelta(minutes=31))
        _notice, merged = self.tell('Pásame el pedido xfavor')
        self.assertFalse(merged)
