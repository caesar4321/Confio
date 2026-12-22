"""Review of 2026-12-07: a person who asked for fewer words still got «Tu día» and saved nothing with «Recordá
que…»; «Tu día» said it had no rate it had given the day before; and "te lo abro" / "que te acabo de abrir" with
nothing opened."""
import json
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase

from users.models import Account, User

from . import daily_brief, memory
from . import memory_rules as rules
from .engine import Toolbelt, TurnResult, Viewer
from .models import AssistantMemory, AssistantMemoryFact
from .test_daily_brief import MORNING, BriefBase

HOME_CHAT = {'HTTP_X_CONFIO_HOME': 'conversation'}


class QuietIsRememberedTests(SimpleTestCase):
    def test_voseo_and_fewer_words_are_memory_requests(self):
        for text in ('Recordá que quiero respuestas claras, directas, sin ambigüedades',
                     'recordá que prefiero respuestas cortas', 'Acordate que hablo portugués',
                     'Tené en cuenta que estudio', 'no me hagas preguntas al final',
                     'Por favor no me mandes notificaciones', 'ya no me mandes más propuestas',
                     'no me escribas por tu cuenta'):
            self.assertEqual(rules.command(text), 'remember', text)
            self.assertFalse(rules.request_never_kept(text), text)  # "cuenta" here is no account
        for text in ('recordame pagar la luz', 'no me llegan las notificaciones', '¿me mandaste un mensaje?',
                     'no me mandaste el comprobante'):
            self.assertEqual(rules.command(text), '', text)

    def test_quiet_is_on_the_closed_list_with_codes_own_sentence(self):
        self.assertEqual(rules.valid(rules.QUIET, 'quiet'), 'quiet')
        self.assertEqual(rules.valid(rules.QUIET, 'talk more'), '')
        self.assertIn('No termines con una pregunta', rules.STYLE[(rules.QUIET, 'quiet')])
        self.assertLessEqual(len(rules.QUIET), 24)  # AssistantMemoryFact.kind
        schema = json.dumps(memory._command_format())
        self.assertIn('"proactivity"', schema)
        self.assertIn('proactivity: quiet', memory.COMMAND_INSTRUCTIONS)


class QuietSkipsTheBriefTests(BriefBase):
    def quiet(self, *, enabled=None, deleted=False, business=False):
        account = Account.objects.get(user=self.user, account_type='personal', account_index=0)
        row = AssistantMemory.objects.create(user=self.user, account=account, facts_enabled=enabled)
        fact = AssistantMemoryFact.objects.create(memory=row, kind=rules.QUIET, value='quiet')
        if deleted:
            fact.delete()
        return row

    def setUp(self):
        super().setUp()
        self.notice()

    def test_no_brief_for_someone_who_asked_for_quiet(self):
        self.quiet(enabled=True)
        self.assertTrue(memory.wants_quiet(self.user))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'nothing')
        self.model.assert_not_called()
        self.assertEqual(self.posts(), [])

    def test_forgotten_or_memory_off_writes_as_before(self):
        self.quiet(enabled=True, deleted=True)
        self.assertFalse(memory.wants_quiet(self.user))
        AssistantMemory.objects.all().delete()
        self.quiet(enabled=False)  # memory switched off: the preference is not applied anywhere
        self.assertFalse(memory.wants_quiet(self.user))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')

    def test_only_the_main_personal_accounts_memory_counts(self):
        second = Account.objects.create(user=self.user, account_type='personal', account_index=1)
        row = AssistantMemory.objects.create(user=self.user, account=second, facts_enabled=True)
        AssistantMemoryFact.objects.create(memory=row, kind=rules.QUIET, value='quiet')
        self.assertFalse(memory.wants_quiet(self.user))  # «Tu día» goes to account #0 only
        self.quiet(enabled=True)
        self.assertTrue(memory.wants_quiet(self.user))

    def test_a_failed_check_never_stops_the_brief(self):
        self.patch('assistant.memory.wants_quiet', side_effect=RuntimeError('db'))
        self.assertEqual(daily_brief.send(self.user, MORNING), 'sent')


class BriefPromptTests(SimpleTestCase):
    def test_its_own_answers_are_facts_and_an_answered_question_is_no_brief(self):
        said = daily_brief.INSTRUCTIONS
        self.assertIn('nunca digas que no tienes un dato que ya le diste', said)
        self.assertIn('repetirle una respuesta no es contarle su día', said)
        self.assertIn('haya pedido que no le escribas', said)
        self.assertNotIn('Termina con una pregunta', said)


def _belt(meta):
    user, _ = User.objects.get_or_create(username='rv32', defaults={'phone_country': 'PE'})
    viewer = Viewer(user=user, account=None, account_type='personal', business_id=None, is_business_owner=False,
                    tz=ZoneInfo('UTC'), request_meta=meta)
    return Toolbelt(viewer, TurnResult(reply=''), analyses_left=0)


class ClaimedOpenTests(TestCase):
    def opened(self, reply, meta=HOME_CHAT):
        from .engine import _open_claimed_agenda, _open_claimed_screen
        belt = _belt(dict(meta))
        belt.result.reply = reply
        _open_claimed_screen(belt, belt.result)
        _open_claimed_agenda(belt, belt.result)
        return [a.get('target') or a['destination'] for a in belt.result.actions]

    def test_te_lo_abro_opens_the_screen_just_named(self):
        # Federico, 2026-12-05: told it was opening, nothing opened.
        reply = ('En esta versión de la app, Inicio pasó a ser este chat, y la pantalla de antes (con tu saldo, tus '
                 'billeteras, Enviar y Recibir) ahora es el menú «Mi dinero». Te lo abro ahora mismo para que puedas '
                 'operar desde ahí.')
        self.assertEqual(self.opened(reply), ['home'])
        self.assertEqual(self.opened('Tu dirección está en Recibir. Te la abro.'), ['receive'])

    def test_an_agenda_it_says_is_here_or_opening_opens(self):
        # 2026-12-22: asked three times where to correct a withdrawal account, told this, and nothing opened.
        for reply in ('Aquí tienes tu Agenda, donde puedes editar tu cuenta del Banco Mercantil Santa Cruz.',
                      'Aquí tienes tu Agenda.',
                      'Abriendo tu Agenda ahora mismo para que puedas editar tu cuenta del Banco Mercantil Santa Cruz.',
                      'Listo. Te abro tu Agenda.', 'Te abro la Agenda.', 'Claro, aquí tienes tu **Agenda**.',
                      'Perfecto, abriendo tu Agenda.', 'Te acabo de abrir tu Agenda.',
                      'Aquí tienes tu Agenda para corregir o eliminar la cuenta. También puedes agregar otra.'):
            self.assertEqual(self.opened(reply), ['agenda'], reply)

    def test_agenda_only_mentioned_changes_nothing(self):
        for reply, opens in (('Tu cuenta está guardada en tu Agenda.', []),
                             ('Aquí tienes los pasos: entra a Perfil y toca Agenda.', []),
                             ('Aquí está tu Agenda si la necesitas.', []), ('¿Quieres que abra tu Agenda?', []),
                             ('Aquí no tienes Agenda.', []),
                             ('Aquí tienes tu Agenda. Toca la tarjeta de abajo.', []),
                             ('Te abro Enviar, y Ana queda guardada en tu Agenda.', ['send']),
                             ('Te llevo a Retirar con la cuenta guardada en tu Agenda.', ['withdraw']),
                             ('Te abro Perfil → Agenda.', ['profile'])):
            self.assertEqual(self.opened(reply), opens, reply)

    def test_agenda_card_already_there_is_enough(self):
        from .engine import _open_claimed_agenda
        belt = _belt(dict(HOME_CHAT))
        belt.result.reply = 'Aquí tienes tu Agenda.'
        belt.navigate('agenda', open_now=False)
        _open_claimed_agenda(belt, belt.result)
        self.assertEqual([a['type'] for a in belt.result.actions], ['card'])

    def test_que_te_acabo_de_abrir_opens_it(self):
        # Alexander, 2026-12-07.
        reply = ('En esta versión de la app, Inicio es este chat con el asistente.\n\nTu cuenta, tu saldo y tus '
                 'billeteras están en Mi dinero, que te acabo de abrir. También puedes entrar tocando el menú (☰) '
                 'arriba a la izquierda o deslizando esta pantalla hacia la derecha.')
        self.assertEqual(self.opened(reply), ['home'])
        self.assertEqual(self.opened('Tus acciones están en Invertir, que te acabo de abrir.'), ['invest'])
        self.assertEqual(self.opened('Ya te abrí Invertir.'), [])  # an earlier turn

    def test_doubtful_ones_open_nothing(self):
        for reply in ('Te lo abro.',                                     # nothing named before
                      'Inicio es este chat. Te lo abro.',                # only this conversation
                      'Tu saldo está en Mi dinero. ¿Te lo abro?',
                      'Tu saldo está en Mi dinero. Si quieres, te lo abro.',
                      'Mi dinero o Recibir, que te acabo de abrir.',
                      'Recibir y Enviar, que te acabo de abrir.',
                      'Inicio, que te acabo de abrir.',
                      'No te acabo de abrir Mi dinero; te indiqué dónde encontrarlo.',
                      'Todavía no te abrí Mi dinero.',
                      'Te abro Inicio, desde donde puedes entrar a Mi dinero.'):
            self.assertEqual(self.opened(reply), [], reply)

    def test_inicio_still_names_one_screen_off_the_chat_home(self):
        self.assertEqual(self.opened('Tu saldo está en Inicio. Te lo abro.', meta={}), ['home'])
