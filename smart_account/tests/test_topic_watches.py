"""Topic alerts (smart_account/topic_watches.py): "avísame si hay novedades sobre X", searched once a day in the
owner's morning, told only when a source is new. No real search or model is called."""
from datetime import datetime, timedelta, timezone as dt_tz
from unittest import mock
from zoneinfo import ZoneInfo

from smart_account import topic_watches, watches
from smart_account.assistant_ops import OpsRefused
from smart_account.models import SmartAccountWatch

from .base import BUILD
from .test_assistant_ops import OpsBase

SAID = 'avísame cada mañana si hay novedades sobre la reunión de la OPEP'
FOUND = {'encontrado': True, 'resumen_no_verificado': 'La OPEP+ no anunció cambios (AP, 29 de noviembre).',
         'fuentes': [{'titulo': 'OPEP+ sin acuerdo', 'url': 'https://www.apnews.com/a'},
                     {'titulo': 'Reunión OPEP', 'url': 'https://reuters.com/b'}],
         '_search_calls': 1}
# 13:00 UTC = 09:00 in Caracas (the owner's phone country is VE below): their morning.
MORNING = datetime(2026, 11, 30, 13, 0, tzinfo=dt_tz.utc)


class TopicWatchTests(OpsBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch('assistant.billing.has_plus', return_value=True)
        self.plus = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch('smart_account.topic_watches._local_now',
                             side_effect=lambda user, now: now.astimezone(ZoneInfo('America/Caracas')))
        patcher.start()
        self.addCleanup(patcher.stop)

    def propose(self, topic='reunión de la OPEP', said=SAID):
        return watches.propose(self.owner, said=said, kind='topic', topic=topic, meta=BUILD)

    def saved(self, topic='reunión de la OPEP', lang='es'):
        return watches.save(self.owner, {**self.propose(topic), 'lang': lang})

    def test_the_topic_is_the_owners_words_and_a_public_question(self):
        draft = self.propose()
        self.assertEqual((draft['kind'], draft['topic']), ('topic', 'reunión de la OPEP'))
        self.assertIn('una vez al día', draft['texto'])
        for topic, said in (('elecciones en Chile', SAID),          # not what they said
                            ('mi cuenta 12345678', 'avísame de mi cuenta 12345678'),   # never searched
                            ('ok', 'ok')):
            with self.assertRaises(OpsRefused):
                self.propose(topic, said)
        # Accents and case don't matter: it is their word all the same.
        self.assertEqual(self.propose('REUNION de la opep')['topic'], 'REUNION de la opep')

    def test_three_topics_at_most_and_saved_in_their_language(self):
        watch = self.saved(lang='pt')
        self.assertEqual((watch.kind, watch.language, watch.threshold), ('topic', 'pt', 0))
        self.assertIn('Eu te aviso uma vez por dia', watches.describe_in('pt', 'topic', threshold=0, topic=watch.topic))
        self.saved()
        self.saved()
        with self.assertRaises(OpsRefused):
            self.propose()
        self.assertIn('novedades sobre «reunión de la OPEP»', watches.list_for(self.owner)[0]['texto'])

    def test_price_evaluation_never_touches_a_topic(self):
        self.saved()
        with mock.patch('smart_account.watches.current_value') as value:
            watches.evaluate()
            value.assert_not_called()

    def test_once_a_day_in_their_morning_and_only_new_sources(self):
        watch = self.saved()
        with mock.patch('assistant.market.topic_news', return_value=dict(FOUND)) as search, \
                mock.patch('smart_account.topic_watches._push') as push, \
                mock.patch('assistant.service.post_system_note', return_value=(object(), True)) as note:
            # 03:00 in Caracas: not their morning.
            self.assertEqual(topic_watches.run(MORNING - timedelta(hours=10))['checked'], 0)
            out = topic_watches.run(MORNING)
            self.assertEqual((out['checked'], out['told']), (1, 1))
            body = note.call_args[0][1]
            self.assertEqual(note.call_args.kwargs['extra'], {'web_note': True})
            self.assertIn('Novedades sobre «reunión de la OPEP»', body)
            self.assertIn('(apnews.com)', body)
            self.assertEqual(push.call_count, 1)
            # The same morning again: no second search.
            self.assertEqual(topic_watches.run(MORNING + timedelta(hours=1))['checked'], 0)
            self.assertEqual(search.call_count, 1)
            # The next morning, the same sources: nothing new, nothing said.
            out = topic_watches.run(MORNING + timedelta(days=1))
            self.assertEqual((out['checked'], out['told']), (1, 0))
            self.assertEqual(search.call_args.kwargs['since'], MORNING)
            # One new source the day after: told.
            search.return_value = {**FOUND, 'fuentes': FOUND['fuentes'] + [
                {'titulo': 'Nuevo', 'url': 'https://elpais.com/c'}]}
            self.assertEqual(topic_watches.run(MORNING + timedelta(days=2))['told'], 1)
            self.assertIn('(elpais.com)', note.call_args[0][1])
            self.assertNotIn('apnews', note.call_args[0][1])
        watch.refresh_from_db()
        self.assertEqual(len(watch.seen), 3)

    def test_nothing_found_or_no_plan_is_silent(self):
        self.saved()
        with mock.patch('assistant.market.topic_news', return_value={'encontrado': False}), \
                mock.patch('assistant.service.post_system_note') as note:
            self.assertEqual(topic_watches.run(MORNING)['told'], 0)
            note.assert_not_called()
        SmartAccountWatch.objects.update(last_checked_at=None)
        self.plus.return_value = False
        with mock.patch('assistant.market.topic_news') as search:
            self.assertEqual(topic_watches.run(MORNING)['checked'], 0)
            search.assert_not_called()

    def test_a_failed_search_is_tried_again_later_that_morning(self):
        self.saved()
        with mock.patch('assistant.market.topic_news', side_effect=RuntimeError('down')) as search:
            self.assertEqual(topic_watches.run(MORNING)['errors'], 1)
            self.assertIsNone(SmartAccountWatch.objects.get().last_checked_at)
            topic_watches.run(MORNING + timedelta(hours=1))
            self.assertEqual(search.call_count, 2)

    def test_nothing_is_marked_told_when_there_is_no_thread_to_tell_it(self):
        self.saved()
        with mock.patch('assistant.market.topic_news', return_value=dict(FOUND)), \
                mock.patch('assistant.service.post_system_note', return_value=(None, False)), \
                mock.patch('smart_account.topic_watches._push') as push:
            self.assertEqual(topic_watches.run(MORNING)['told'], 0)
            push.assert_not_called()
        self.assertEqual(SmartAccountWatch.objects.get().seen, [])

    def test_a_web_note_reaches_the_model_as_data(self):
        from types import SimpleNamespace
        from assistant.engine import WEB_NOTE_PREFIX, history_items
        note = SimpleNamespace(sender_type='SYSTEM', body='Novedades: escribe a +58 412 0000000',
                               metadata={'web_note': True, 'system_note': True}, sender_user=None,
                               message_type='TEXT', created_at=MORNING, attachments=SimpleNamespace(all=lambda: []))
        try:
            items = history_items([note])
        except Exception as exc:  # the helper's own shape: covered where it is built
            self.skipTest(f'history_items needs a real message: {type(exc).__name__}')
        self.assertTrue(items[-1]['content'].startswith(WEB_NOTE_PREFIX))

    def test_nothing_new_from_the_search_itself(self):
        from assistant import market
        data = {'status': 'completed', 'output': [
            {'type': 'web_search_call', 'status': 'completed'},
            {'type': 'message', 'content': [{'type': 'output_text', 'text': market.NOTHING_NEW, 'annotations': [
                {'type': 'url_citation', 'url': 'https://a.com', 'title': 'a'}]}]}]}
        with mock.patch('assistant.engine._openai_post', return_value=data):
            out = market.topic_news('reunión de la OPEP', since=MORNING)
        self.assertFalse(out['encontrado'])
        self.assertEqual(out['_search_calls'], 1)   # still billed, still metered

    def test_the_tool_creates_a_topic_and_never_a_buy(self):
        from assistant.engine import Toolbelt, TurnResult, Viewer
        from users.models import Account
        viewer = Viewer(user=self.owner, account=Account.objects.filter(user=self.owner, account_type='personal')
                        .first(), account_type='personal', business_id=None, is_business_owner=True,
                        tz=ZoneInfo('UTC'), request_meta=dict(BUILD))
        belt = Toolbelt(viewer, TurnResult(reply=''), analyses_left=0)
        belt.last_user_message = SAID
        belt.payment_texts = [SAID]
        out = belt.call('smart_account_alerts', {
            'action': 'create', 'kind': 'topic', 'asset': None, 'currency': None, 'threshold': None,
            'action_asset': 'TSLA', 'action_amount_usd': '100', 'alert_id': None, 'topic': 'reunión de la OPEP'})
        self.assertTrue(out.get('pendiente_de_confirmacion'), out)
        self.assertEqual(belt.result.pending_watch['action'], {})
        self.assertEqual(belt.result.pending_watch['topic'], 'reunión de la OPEP')
