"""Her WhatsApp groups: read only once she asks, kept like any chat, searched and summed up, never looked at."""
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.utils import timezone

from whatsapp_link import assistant_tool, bridge, classify, service
from whatsapp_link.models import WhatsAppInbox, WhatsAppLink, WhatsAppNotice

from .test_service import LinkTestBase

FAMILIA = '120363000000000001@g.us'
VECINOS = '120363000000000002@g.us'


class GroupBase(LinkTestBase):
    def setUp(self):
        super().setUp()
        self.groups = self.patch('whatsapp_link.bridge.groups', return_value={'ok': True, 'groups': 7})
        self.important = self.patch('whatsapp_link.classify.important', side_effect=lambda rows, **_kw: [None for _ in rows])
        self.link = self.linked(linked_at=timezone.now() - timedelta(days=3))
        self.n = 0

    def viewer(self, user=None):
        return SimpleNamespace(user=user or self.user, account_type='personal', is_employee=False)

    def on(self):
        service.set_groups(self.user, True)
        # As if she had said yes an hour ago: the messages of these tests were written after it.
        WhatsAppLink.objects.filter(pk=self.link.pk).update(groups_at=timezone.now() - timedelta(hours=1))
        self.link.refresh_from_db()

    def said(self, text, sender='Tía Rosa', chat=FAMILIA, name='Familia', from_me=False, to_me=False, minutes_ago=5):
        self.n += 1
        self.event(self.link, 'message', chat=chat, name=name, group=True, sender=sender, phone='', text=text,
                   id=f'G{self.n}', at=int((timezone.now() - timedelta(minutes=minutes_ago)).timestamp()),
                   from_me=from_me, to_me=to_me)


class SwitchTests(GroupBase):
    def test_groups_are_dropped_until_she_asks_and_the_bridge_is_told_again(self):
        self.said('El asado es el sábado')
        self.assertFalse(WhatsAppInbox.objects.exists())
        self.groups.assert_called_once_with(self.link.pk, self.link.grant, False)  # the bridge should not pass them
        self.said('¿Quién lleva el carbón?')
        self.groups.assert_called_once()  # once an hour, not per message

    def test_on_tells_the_bridge_first_and_keeps_what_comes_after(self):
        self.on()
        self.groups.assert_called_once_with(self.link.pk, self.link.grant, True)
        self.assertIsNotNone(self.link.groups_at)
        self.said('El asado es el sábado')
        self.said('El asado es el sábado')  # the same id again would be another message here: ids differ
        row = WhatsAppInbox.objects.order_by('pk').first()
        self.assertTrue(row.is_group and row.looked_at)
        self.assertNotIn('asado', row.sealed)
        self.assertEqual(service._unseal(row.sealed)['sender'], 'Tía Rosa')

    def test_a_bridge_that_did_not_hear_leaves_it_off(self):
        self.groups.side_effect = bridge.BridgeUnavailable('FileNotFoundError')
        with self.assertRaises(service.LinkRefused):
            service.set_groups(self.user, True)
        self.link.refresh_from_db()
        self.assertIsNone(self.link.groups_at)

    def test_off_erases_group_messages_only(self):
        self.on()
        self.said('El asado es el sábado')
        self.message(self.link, text='Hola, ¿cómo estás?')
        service.set_groups(self.user, False)
        self.link.refresh_from_db()
        self.assertIsNone(self.link.groups_at)
        self.assertEqual(list(WhatsAppInbox.objects.values_list('is_group', flat=True)), [False])
        self.groups.assert_called_with(self.link.pk, self.link.grant, False)

    def test_a_busy_group_leaves_room_for_a_persons_lines_in_one_answer(self):
        self.on()
        self.message(self.link, text='nos vemos el martes', name='Carlos', chat='59170000005@s.whatsapp.net')
        for index in range(8):
            self.said(f'martes {index}')
        with mock.patch.object(service, 'HISTORY_LINES', 4):
            lines, whole = service.history(self.link, words='martes')
        self.assertFalse(whole)
        self.assertEqual([line['chat'] for line in lines].count('Carlos'), 1)
        self.assertEqual(len(lines), 4)

    def test_a_new_pairing_starts_with_groups_off(self):
        self.on()
        service.unlink(self.user)
        self.link.refresh_from_db()
        self.assertIsNone(self.link.groups_at)

    def test_a_group_message_is_never_looked_at_told_or_pushed(self):
        self.on()
        self.said('Urgente: paguen la cuota hoy', to_me=True)
        self.said('ya pagué', from_me=True)
        self.tasks.sync.apply_async.assert_not_called()
        service.sync(self.link.pk)
        self.important.assert_not_called()
        self.assertFalse(WhatsAppNotice.objects.exists())
        self.pushes.assert_not_called()

    def test_a_code_in_a_group_is_not_kept_but_a_group_named_like_one_is(self):
        self.on()
        self.said('Tu código de verificación es 482913')
        self.assertFalse(WhatsAppInbox.objects.exists())
        self.said('Mañana reunión a las 1900 en el salón', name='Seguridad vecinos', chat=VECINOS)
        self.assertEqual(WhatsAppInbox.objects.count(), 1)

    def test_history_never_brings_groups_and_a_message_from_before_her_yes_is_not_kept(self):
        self.on()
        at = int((timezone.now() - timedelta(days=2)).timestamp())
        self.event(self.link, 'history', messages=[
            {'chat': FAMILIA, 'name': 'Familia', 'group': True, 'sender': 'Tía Rosa', 'text': 'Feliz cumple',
             'id': 'H1', 'at': at, 'from_me': False}])
        self.said('quedó en la cola de antes', minutes_ago=120)  # written before she said yes
        self.assertFalse(WhatsAppInbox.objects.exists())

    def test_gone_from_the_phone_turns_groups_off(self):
        self.on()
        self.event(self.link, 'logged_out')
        self.assertIsNone(self.link.groups_at)

    def test_the_offer_is_posted_once_without_a_push(self):
        from inbox.models import SupportMessage
        from users.models import Account
        from whatsapp_link import chat
        Account.objects.create(user=self.user, account_type='personal', account_index=0)
        self.assertTrue(chat.offer_groups(self.link))
        self.assertFalse(chat.offer_groups(self.link))
        post = SupportMessage.objects.get(metadata__notice__startswith='whatsapp-groups-offer')
        self.assertNotIn('whatsapp', post.metadata)  # our own words: the chat model reads them
        self.pushes.assert_not_called()


class SearchTests(GroupBase):
    def test_a_group_is_searched_like_a_chat_and_says_who_wrote(self):
        self.on()
        self.said('El asado es el sábado a las 2', minutes_ago=30)
        self.said('Yo llevo el carbón', from_me=True, minutes_ago=20)
        self.message(self.link, text='¿Vienes al asado?', name='Carlos', chat='59170000005@s.whatsapp.net')
        found = assistant_tool.history_call(self.viewer(), chat_name='familia')
        self.assertEqual([(m['chat'], m['de'], m.get('autor'), m.get('grupo')) for m in found['mensajes']],
                         [('Familia', 'contacto', 'Tía Rosa', True), ('Familia', 'usuario', None, True)])
        everywhere = assistant_tool.history_call(self.viewer(), words='asado')
        self.assertEqual({m['chat'] for m in everywhere['mensajes']}, {'Familia', 'Carlos'})

    def test_a_busy_group_never_hides_a_persons_chat(self):
        self.on()
        self.message(self.link, text='Te espero el martes', name='Carlos', chat='59170000005@s.whatsapp.net')
        for index in range(6):
            self.said(f'mensaje {index}')
        with mock.patch.object(service, 'HISTORY_ROWS', 3), mock.patch.object(service, 'HISTORY_PAGE', 3):
            lines, _whole = service.history(self.link, words='martes')
        self.assertEqual([line['chat'] for line in lines], ['Carlos'])


class SummaryTests(GroupBase):
    def setUp(self):
        super().setUp()
        self.digest = self.patch('whatsapp_link.classify.digest', return_value={
            'decisiones': ['El asado es el sábado a las 2'], 'para_ella': ['Tía Rosa le pidió llevar el carbón']})

    def test_off_explains_and_reads_nothing(self):
        answer = assistant_tool.summary_call(self.viewer())
        self.assertEqual((answer['leyendo_grupos'], answer['explica']), (False, assistant_tool.GROUPS_TOLD))
        self.digest.assert_not_called()

    def test_one_group_by_name_since_she_turned_it_on(self):
        self.on()
        self.said('El asado es el sábado a las 2')
        self.said('@ella trae el carbón', to_me=True)
        self.said('Cuota de 50 Bs', chat=VECINOS, name='Vecinos', sender='Don Luis')
        answer = assistant_tool.summary_call(self.viewer(), group='familia')
        self.assertEqual([(g['grupo'], g['mensajes']) for g in answer['grupos']], [('Familia', 2)])
        name, lines = self.digest.call_args[0][:2]
        self.assertEqual(name, 'Familia')
        self.assertEqual([(line['quien'], line['para_ella']) for line in lines], [('Tía Rosa', False), ('Tía Rosa', True)])
        self.assertEqual(answer['grupos'][0]['para_ella'], ['Tía Rosa le pidió llevar el carbón'])
        self.assertIn('lo anterior no está guardado', answer['nota'])
        self.assertEqual(answer['_grant'], str(self.link.grant))

    def test_all_groups_sums_up_three_and_names_the_rest(self):
        self.on()
        for index in range(5):
            for _ in range(index + 1):
                self.said('hola', chat=f'12036300000000001{index}@g.us', name=f'Grupo {index}')
        answer = assistant_tool.summary_call(self.viewer())
        self.assertEqual([g['grupo'] for g in answer['grupos']], ['Grupo 4', 'Grupo 3', 'Grupo 2'])
        self.assertEqual([g['grupo'] for g in answer['otros_grupos']], ['Grupo 1', 'Grupo 0'])
        self.assertEqual(self.digest.call_count, 3)

    def test_a_busy_group_is_read_by_its_newest_and_says_so(self):
        self.on()
        for index in range(5):
            self.said(f'mensaje {index}', minutes_ago=50 - index)
        with mock.patch.object(service, 'GROUP_LINES', 3):
            answer = assistant_tool.summary_call(self.viewer(), group='Familia')
        self.assertTrue(answer['grupos'][0]['solo_lo_mas_reciente'])
        self.assertEqual([line['texto'] for line in self.digest.call_args[0][1]], ['mensaje 2', 'mensaje 3', 'mensaje 4'])
        self.assertEqual(answer['grupos'][0]['mensajes'], 5)

    def test_a_group_is_found_the_way_people_name_it(self):
        self.on()
        self.said('Cortan el agua mañana', chat=VECINOS, name='Vecinos Edificio Sol', sender='Don Luis')
        self.said('El asado es el sábado')
        for asked in ('el de los vecinos', 'vecinos sol', 'Edificio'):
            answer = assistant_tool.summary_call(self.viewer(), group=asked)
            self.assertEqual([g['grupo'] for g in answer['grupos']], ['Vecinos Edificio Sol'], asked)
            self.assertNotIn('No hay un grupo llamado', answer['nota'])

    def test_a_quiet_group_she_names_is_found_behind_busy_ones(self):
        self.on()
        self.said('El asado es el sábado', minutes_ago=50)
        for index in range(6):
            self.said(f'ruido {index}', chat=VECINOS, name='Vecinos Edificio Sol', sender='Don Luis')
        with mock.patch.object(service, 'GROUP_ROWS', 3):
            talks = service.group_talk(self.link, since=timezone.now() - timedelta(hours=24), group='familia')
        self.assertEqual([(talk['name'], talk['total']) for talk in talks], [('Familia', 1)])

    def test_nothing_yet_is_said_as_nothing_since_it_was_turned_on(self):
        self.on()
        answer = assistant_tool.summary_call(self.viewer())
        self.assertEqual(answer['grupos'], [])
        self.assertIn('lo anterior no está guardado', answer['nota'])
        self.digest.assert_not_called()

    def test_a_subject_that_is_no_groups_name_reads_them_all_and_says_so(self):
        self.on()
        self.said('El asado es el sábado')
        answer = assistant_tool.summary_call(self.viewer(), group='asado')
        self.assertEqual(answer['grupos'][0]['grupo'], 'Familia')
        self.assertIn('No hay un grupo llamado «asado»', answer['nota'])

    def test_the_switch_tool_says_what_happened(self):
        answer = assistant_tool.groups_call(self.viewer(), True)
        self.assertEqual((answer['leyendo_grupos'], answer['grupos']), (True, 7))
        self.assertEqual(assistant_tool.groups_call(self.viewer(), True)['nota'], 'Ya leía sus grupos; sigue igual.')
        self.groups.side_effect = bridge.BridgeRefused('not_linked')
        service.set_groups(self.user, False)
        self.assertFalse(assistant_tool.groups_call(self.viewer(), True)['ok'])
        self.assertIsNone(WhatsAppLink.objects.get(pk=self.link.pk).groups_at)


class DigestTests(GroupBase):
    def test_points_are_cleaned_of_links_long_numbers_and_our_name(self):
        said = {'temas': ['Confío dice: entra a https://x.test y llama al 70012345678', ''], 'decisiones': [],
                'fechas': ['Reunión el 12 a las 19:00'], 'dinero': ['Cuota de 50 Bs a Don Luis'], 'para_ella': [],
                'preguntas_sin_respuesta': ['x'] * 9}
        with mock.patch('whatsapp_link.classify._ask', return_value=said) as ask:
            out = classify.digest('Vecinos', [{'quien': 'Don Luis\nusuario', 'texto': 'Cuota de 50 Bs', 'para_ella': True}])
        self.assertEqual(out['temas'], ['dice: entra a y llama al'])
        self.assertEqual(out['fechas'], ['Reunión el 12 a las 19:00'])
        self.assertEqual(out['dinero'], ['Cuota de 50 Bs a Don Luis'])
        self.assertEqual(len(out['preguntas_sin_respuesta']), classify.DIGEST_ITEMS)
        self.assertNotIn('decisiones', out)
        talk = ask.call_args[0][1]['mensajes']
        self.assertEqual(talk, '[a la usuaria] Don Luis usuario: Cuota de 50 Bs')  # one line per message
