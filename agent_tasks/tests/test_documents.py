"""A government document (documents.py): only an official site, her details typed by code after she approved them,
her CAPTCHA and sign-in on her own screen, never a fee or a filing, and the PDF kept encrypted and opened only by a
short link."""
import base64
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from agent_tasks import browsers, document_tool, documents, notes, runner, service, sites
from agent_tasks.models import AgentTask
from agent_tasks.tests.base import element, snap
from agent_tasks.tests.test_runner import StepBase, field

GOV = 'policia.gov.co'
HOME = 'https://antecedentes.policia.gov.co:7005/WebJudicial/'
GOAL = 'sácame mi certificado de antecedentes judiciales'
PDF = b'%PDF-1.7\n' + b'0' * 2000 + b'\n%%EOF'
BUILD = {'HTTP_X_CONFIO_VERSION': '5.6.0', 'HTTP_X_CONFIO_BROWSER_TASKS': '1', 'HTTP_X_CONFIO_STORE_SCREEN': '1',
         'HTTP_X_CONFIO_DOCUMENTS': '1'}


class GovernmentSiteTests(SimpleTestCase):
    def test_only_an_official_host_and_its_body(self):
        self.assertEqual(sites.government('antecedentes.policia.gov.co:7005'), 'policia.gov.co')
        self.assertEqual(sites.government('https://www.gob.mx/curp'), 'gob.mx')
        self.assertEqual(sites.government('detran.sp.gov.br'), 'detran.sp.gov.br')
        self.assertEqual(sites.government('registrocivil.cl'), 'registrocivil.cl')
        self.assertEqual(sites.government('saime.gob.ve'), 'saime.gob.ve')
        # Only each country's own suffix: "gob.co" or "gov.mx" are names anyone may hold.
        for other in ('amazon.com', 'x.gob.mx.evil.com', 'gob.mx-tramites.com', '', None, 'policia.gov.co.co',
                      'tramites.gob.co', 'sat.gov.mx', 'registro.go.pe', 'x.gov.cl', 'x.gob.uy'):
            self.assertIsNone(sites.government(other), other)

    def test_a_document_stays_on_its_countrys_official_sites(self):
        self.assertTrue(sites.within(HOME, GOV))
        self.assertTrue(sites.within('https://www.gov.co/inicio', GOV))   # the state's own sign-in
        self.assertFalse(sites.within('https://www.gob.mx/', GOV))       # another country's
        self.assertFalse(sites.within('https://policia-gov-co.com/', GOV))

    def test_a_state_site_is_never_a_store(self):
        self.assertIsNone(sites.store('dian.gov.co'))

    def test_only_a_real_pdf_is_kept(self):
        self.assertTrue(documents._is_pdf(PDF))
        self.assertFalse(documents._is_pdf(b'<html>' + b'0' * 2000))
        self.assertFalse(documents._is_pdf(b'%PDF-1.7'))   # too small to be a document
        self.assertFalse(documents._is_pdf(b'%PDF-' + b'0' * (documents.MAX_BYTES + 1)))

    def test_a_file_name_is_plain(self):
        self.assertEqual(documents.document_name('Certificado de antecedentes'), 'Certificado de antecedentes')
        self.assertEqual(documents.document_name('Pague 50.000 en pagos-gob.com'), 'Pague en pagos gob com')
        self.assertEqual(documents.document_name('123'), 'documento')
        self.assertEqual(documents.file_name('Certificado de antecedentes'), 'Certificado-de-antecedentes.pdf')
        self.assertEqual(documents.file_name('../../etc"'), 'etc.pdf')
        self.assertEqual(documents.file_name(''), 'documento.pdf')


class StartTests(StepBase):
    def setUp(self):
        super().setUp()
        self.allowed = self.patch('payment_accounts.payment_intents.allowed', return_value=True)

    def test_a_held_account_gets_nothing(self):
        self.allowed.return_value = False
        with self.assertRaises(service.TaskRefused) as refused:
            service.start(self.account, self.user, goal=GOAL, site=GOV, meta=BUILD, kind='document')
        self.assertEqual(refused.exception.code, 'unavailable')

    def test_only_an_official_site_on_a_build_that_shows_the_screen(self):
        with self.assertRaises(service.TaskRefused) as refused:
            service.start(self.account, self.user, goal=GOAL, site='amazon.com', meta=BUILD, kind='document')
        self.assertEqual(refused.exception.code, 'not_government')
        older = {key: value for key, value in BUILD.items() if key != 'HTTP_X_CONFIO_DOCUMENTS'}
        with self.assertRaises(service.TaskRefused) as refused:
            service.start(self.account, self.user, goal=GOAL, site=GOV, meta=older, kind='document')
        self.assertEqual(refused.exception.code, 'update_app_documents')

    def test_nothing_is_paid_so_no_rail_is_asked(self):
        task = service.start(self.account, self.user, goal=GOAL, site='antecedentes.policia.gov.co:7005/WebJudicial/',
                             meta=BUILD, kind='document')
        self.assertEqual((task.kind, task.site, task.state), ('document', GOV, 'queued'))
        self.assertEqual(task.order['start'], 'https://antecedentes.policia.gov.co:7005/WebJudicial/')
        self.payable.assert_not_called()
        self.assertEqual(documents.start_url(task), 'https://antecedentes.policia.gov.co:7005/WebJudicial/')
        self.assertIn('tu documento', self.post.call_args.args[1])

    def test_the_browser_solves_no_captcha_and_keeps_no_sign_in(self):
        self.vendor.create_profile.return_value = 'profile-gov'
        self.vendor.open.return_value = browsers.Session('s-2', 'wss://b', timezone.now() + timedelta_minutes(20))
        task = self.step(self.make_task(kind='document', goal=GOAL, site=GOV, country='', state='queued',
                                        session_id='', connect_url='', session_expires_at=None,
                                        order={'start': HOME}))
        self.assertEqual(task.state, 'working')
        kwargs = self.vendor.open.call_args.kwargs
        self.assertFalse(kwargs['solve_captchas'])
        self.assertFalse(kwargs['persist'])
        self.browser.goto.assert_called_once_with(HOME)


def timedelta_minutes(minutes):
    from datetime import timedelta
    return timedelta(minutes=minutes)


class DocumentStepTests(StepBase):
    def setUp(self):
        super().setUp()
        self.document = self.patch('agent_tasks.agent.document', return_value=('wait', {}))
        self.upload = self.patch('security.s3_utils.upload_object', return_value='')
        self.user.first_name, self.user.last_name, self.user.email = 'Ana', 'Pérez', 'ana@example.com'
        self.user.save()

    def task(self, **over):
        return self.make_task(kind='document', goal=GOAL, site=GOV, country='', shows_screen=True, **over)

    def page(self, text='Consulta de antecedentes', elements=(), **over):
        return snap(text, HOME, elements=list(elements), **over)

    def test_a_captcha_the_model_names_is_hers_on_the_screen(self):
        # Letters in a picture: only the model that sees the page can tell.
        self.document.return_value = ('captcha', {})
        task = self.task()
        for _ in range(runner.CAPTCHA_LOOKS + 1):
            task = self.step(task, self.page())
        self.assertEqual((task.state, task.reason), ('needs_person', runner.CAPTCHA))

    def test_the_result_page_is_kept_as_an_encrypted_pdf(self):
        self.browser.call.return_value = {'data': base64.b64encode(PDF).decode()}
        self.document.return_value = ('document_ready', {'how': 'page', 'ref': 0,
                                                         'name': 'Certificado de antecedentes'})
        task = self.step(self.task(), self.page('No tiene asuntos pendientes con las autoridades judiciales'))
        self.assertEqual((task.state, task.reason), ('stopped', 'document'))
        kept = task.order['document']
        self.assertTrue(kept['key'].startswith(f'agent-documents/{self.user.pk}/'))
        self.assertEqual((kept['size'], kept['name']), (len(PDF), 'Certificado de antecedentes'))
        body = self.upload.call_args.kwargs['body']
        self.assertNotIn(b'%PDF', body)   # encrypted before it leaves
        self.assertIn('Certificado de antecedentes', self.post.call_args.args[1])
        self.assertEqual(self.browser.call.call_args.args[0], 'Page.printToPDF')

    def test_only_the_file_its_press_downloads_is_kept_and_the_vendor_copy_deleted(self):
        earlier = {'id': 'd-0', 'name': 'aviso.pdf', 'size': len(PDF), 'mime': 'application/pdf', 'at': '1'}
        mine = {'id': 'd-1', 'name': 'certificado.pdf', 'size': len(PDF), 'mime': 'application/pdf', 'at': '2'}
        self.vendor.downloads.side_effect = [[earlier], [mine, earlier]]
        self.vendor.download.return_value = PDF
        self.document.return_value = ('document_ready', {'how': 'download', 'ref': 0, 'name': 'Certificado'})
        task = self.step(self.task(), self.page('Su certificado', [element('Descargar PDF', ref=0)]))
        self.reader.click.assert_called_once()
        self.assertEqual((task.state, task.reason), ('stopped', 'document'))
        self.vendor.download.assert_called_once_with('d-1', max_bytes=documents.MAX_BYTES)
        self.vendor.delete_download.assert_called_once_with('d-1')
        self.assertIsNone(task.order['document_pending'])
        self.assertEqual(task.order['document']['key'], self.upload.call_args.kwargs['key'])

    def test_a_vendor_outage_is_not_read_as_no_file(self):
        self.patch('agent_tasks.documents.DOWNLOAD_LOOKS', new=2)
        self.vendor.downloads.side_effect = [[], browsers.BrowserUnavailable('down'), browsers.BrowserUnavailable('down')]
        self.document.return_value = ('document_ready', {'how': 'download', 'ref': 0, 'name': 'Certificado'})
        task = self.step(self.task(), self.page('Su certificado', [element('Descargar PDF', ref=0)]))
        self.assertIn('could not be read', task.history[-1]['result'])
        self.upload.assert_not_called()

    def test_a_file_that_is_not_a_pdf_is_refused(self):
        self.patch('agent_tasks.documents.DOWNLOAD_LOOKS', new=1)
        self.vendor.downloads.side_effect = [[], [{'id': 'd-2', 'name': 'x.pdf', 'size': 0, 'mime': '', 'at': ''}]]
        self.vendor.download.return_value = b'<html>not a pdf</html>' * 100
        self.document.return_value = ('document_ready', {'how': 'download', 'ref': 0, 'name': 'Certificado'})
        task = self.step(self.task(), self.page('Su certificado', [element('Descargar PDF', ref=0)]))
        self.assertEqual(task.state, 'working')
        self.assertIn('no PDF was downloaded', task.history[-1]['result'])
        self.vendor.delete_download.assert_called_once_with('d-2')
        self.upload.assert_not_called()

    def test_a_sign_in_is_hers_on_the_screen_and_never_typed(self):
        sign_in = snap(url=f'{HOME}login', secret=True, elements=[field('Usuario', 0), field('Clave', 1, 'password')])
        sign = self.patch('agent_tasks.operate.sign_in')
        # A password box alone hands nothing over: the model reads the page and asks for her sign-in.
        task = self.step(self.task(), sign_in)
        self.assertEqual(task.state, 'working')
        self.document.return_value = ('sign_in', {})
        task = self.step(task, sign_in)
        self.assertEqual((task.state, task.reason), ('needs_person', 'gov_login'))
        sign.assert_not_called()
        self.reader.type.assert_not_called()
        self.assertIn('no la veo ni la guardo', self.post.call_args.args[1])
        # She signs in and says so; asked again and again, it stops instead of looping.
        task.counts = {**(task.counts or {}), 'gov_logins': documents.MAX_LOGINS}
        task.state, task.reason = 'working', ''
        task.save()
        task = self.step(task, sign_in)
        self.assertEqual((task.state, task.reason), ('stopped', 'sign_in'))
        self.assertIn('siguió pidiendo que inicies sesión', notes.stopped_text(task, task.reason))

    def test_an_approval_covers_only_the_host_it_named(self):
        form = self.page('Datos', [field('Nombres y apellidos', 0)])
        self.document.return_value = ('fill_guest', {'fields': [{'ref': 0, 'key': 'full_name'}]})
        task = self.step(self.task(), form)
        self.assertIn('antecedentes.policia.gov.co', task.order['request']['what'])
        task = self.step(service.answer_request(self.account, self.user, task.internal_id, True), form)
        self.assertEqual(self.reader.type.call_count, 1)
        other = snap('Datos', 'https://www.gov.co/tramite', elements=[field('Nombres y apellidos', 0)])
        task = self.step(task, other)
        self.assertEqual((task.state, task.reason), ('needs_person', 'act'))   # asked again for www.gov.co
        self.assertEqual(self.reader.type.call_count, 1)

    def test_her_document_type_and_a_number_field(self):
        from security.models import IdentityVerification
        self.patch('security.identity_status.current_document', return_value=mock.Mock(
            spec=IdentityVerification, verified_first_name='Ana', verified_last_name='Pérez', document_type='national_id',
            document_issuing_country='COL',
            document_number='1020304050', verified_date_of_birth=None, verified_nationality='', verified_address='',
            verified_city='', verified_state='', verified_postal_code='', verified_country=''))
        self.reader.choose.side_effect = lambda element, text: '' if text == 'Cédula' else 'no such option'
        form = self.page('Consulta', [element('Tipo de documento', ref=0, tag='select'),
                                      field('Número de documento', 1, 'number')])
        self.document.return_value = ('fill_guest', {'fields': [{'ref': 0, 'key': 'document_type'},
                                                                {'ref': 1, 'key': 'document'}]})
        task = self.step(self.task(), form)
        self.assertNotIn('1020304050', task.order['request']['what'])
        task = self.step(service.answer_request(self.account, self.user, task.internal_id, True), form)
        self.assertEqual([call.args[1] for call in self.reader.choose.call_args_list],
                         ['Cédula de Ciudadanía', 'Cédula de Identidad', 'Cédula'])
        self.assertEqual(self.reader.type.call_args.args[1], '1020304050')
        self.assertIn('filled: document_type, document', task.history[-1]['result'])

    def test_a_cedula_of_another_country_is_never_typed_as_this_ones(self):
        from security.models import IdentityVerification
        self.patch('security.identity_status.current_document', return_value=mock.Mock(
            spec=IdentityVerification, verified_first_name='Ana', verified_last_name='Pérez', document_type='national_id',
            document_issuing_country='VEN', document_number='12345678', verified_date_of_birth=None,
            verified_nationality='', verified_address='', verified_city='', verified_state='',
            verified_postal_code='', verified_country=''))
        form = self.page('Consulta', [field('Número de documento', 0)])
        self.document.return_value = ('fill_guest', {'fields': [{'ref': 0, 'key': 'document'}]})
        task = self.step(self.task(), form)
        self.assertEqual(task.state, 'working')
        self.assertIn('not from this country', task.history[-1]['result'])
        self.reader.type.assert_not_called()

    def test_a_fee_or_a_filing_is_never_pressed(self):
        self.judge.side_effect = None
        self.judge.return_value = ('card', 'pays a fee')
        self.document.return_value = ('press', {'ref': 0})
        task = self.step(self.task(), self.page('Pagar derechos', [element('Pagar tasa', ref=0)]))
        self.reader.click.assert_not_called()
        self.assertIn('needs_payment', task.history[-1]['result'])

    def test_her_details_wait_for_her_yes_and_are_said_as_a_document(self):
        form = self.page('Datos del ciudadano', [field('Nombres y apellidos', 0), field('Correo electrónico', 1,
                                                                                        'email')])
        self.document.return_value = ('fill_guest', {'fields': [{'ref': 0, 'key': 'full_name'},
                                                                 {'ref': 1, 'key': 'email'}]})
        task = self.step(self.task(), form)
        self.assertEqual((task.state, task.reason), ('needs_person', 'act'))
        self.assertIn('sacar tu documento', self.post.call_args.args[1])
        self.reader.type.assert_not_called()
        task = self.step(service.answer_request(self.account, self.user, task.internal_id, True), form)
        self.assertEqual([call.args[1] for call in self.reader.type.call_args_list], ['Ana Pérez', 'ana@example.com'])
        self.document.return_value = ('wait', {})
        self.step(task, self.page('Revise: ana@example.com'))
        shown = self.document.call_args.args[1]
        self.assertNotIn('ana@example.com', shown.text)

    def test_a_give_up_says_what_she_does_herself(self):
        self.document.return_value = ('give_up', {'reason': 'needs_payment', 'why': 'hay que pagar una tasa'})
        task = self.step(self.task(), self.page())
        self.assertEqual((task.state, task.reason), ('stopped', 'needs_payment'))
        self.assertIn('no lo pago yo', notes.stopped_text(task, task.reason))


@override_settings(AGENT_TASKS_ENABLED=True)
class LinkTests(StepBase):
    def kept(self):
        return self.make_task(kind='document', goal=GOAL, site=GOV, country='', state='stopped', reason='document',
                              order={'document': {'key': 'agent-documents/1/x.pdf.enc', 'name': 'Certificado',
                                                  'size': len(PDF)}})

    def test_only_her_fresh_link_opens_it(self):
        task = self.kept()
        path, seconds, name = service.document_link(self.account, self.user, task.internal_id)
        self.assertTrue(path.startswith('/graphql/agent-document/'))
        self.assertEqual((seconds, name), (documents.LINK_SECONDS, 'Certificado.pdf'))
        from django.test import RequestFactory
        from django.urls import resolve

        from agent_tasks.views import document
        match = resolve(path)
        self.assertIs(match.func, document)
        with mock.patch('agent_tasks.documents.read', return_value=(PDF, 'Certificado')):
            response = document(RequestFactory().get(path), **match.kwargs)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(response.content, PDF)
        self.assertEqual(document(RequestFactory().get('/x/'), token='forged').status_code, 404)
        other, account = self.person()
        with self.assertRaises(service.TaskRefused):
            service.document_link(account, other, task.internal_id)

    def test_an_old_link_is_dead(self):
        task = self.kept()
        path, _, _ = service.document_link(self.account, self.user, task.internal_id)
        later = timezone.now().timestamp() + documents.LINK_SECONDS + 5
        with mock.patch('django.core.signing.time.time', return_value=later):
            self.assertIsNone(documents.task_of_token(path.split('/')[-2]))

    def test_the_sweep_deletes_it_after_its_days(self):
        task = self.kept()
        AgentTask.objects.filter(pk=task.pk).update(updated_at=timezone.now() - timedelta_minutes(
            60 * 24 * (documents.KEEP_DAYS + 1)))
        client = mock.MagicMock()
        with mock.patch('boto3.client', return_value=client):
            service._sweep()
        client.delete_object.assert_called_once()
        task.refresh_from_db()
        self.assertEqual(task.order['document'], {'name': 'Certificado', 'deleted': True})
        client.delete_object.reset_mock()
        # An upload its task never recorded (cancelled while it was kept) is found and deleted too.
        lost = self.make_task(kind='document', goal=GOAL, site=GOV, country='', state='cancelled',
                              order={'document_pending': {'key': 'agent-documents/1/y.pdf.enc', 'bucket': 'b'}})
        AgentTask.objects.filter(pk=lost.pk).update(updated_at=timezone.now() - timedelta_minutes(30))
        with mock.patch('boto3.client', return_value=client):
            service._sweep()
        client.delete_object.assert_called_once_with(Bucket='b', Key='agent-documents/1/y.pdf.enc')
        lost.refresh_from_db()
        self.assertIsNone(lost.order['document_pending'])
        with self.assertRaises(service.TaskRefused):
            service.document_link(self.account, self.user, task.internal_id)


class CardTests(SimpleTestCase):
    def test_the_note_has_the_document_card(self):
        task = SimpleNamespace(kind='document', internal_id='00000000-0000-0000-0000-000000000001', user=object(),
                               order={'document': {'key': 'agent-documents/1/x.pdf.enc', 'name': 'Certificado'}})
        with mock.patch('assistant.service.post_system_note', return_value=(None, False)) as post:
            notes.post(task, 'Listo', 'end')
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs['actions'][0], {'type': 'task', 'label': 'Ver documento', 'target': task.internal_id})
        self.assertEqual(kwargs['extra'], {'agent_document': {'task': task.internal_id, 'name': 'Certificado'}})
        self.assertNotIn('agent-documents', str(kwargs))


class ToolTests(StepBase):
    def setUp(self):
        super().setUp()
        self.patch('payment_accounts.payment_intents.allowed', return_value=True)

    def viewer(self):
        return SimpleNamespace(user=self.user, account=self.account, account_type='personal', is_employee=False,
                               request_meta=BUILD)

    def test_only_an_official_site_and_never_after_reading_the_web(self):
        answer, task = document_tool.call(self.viewer(), [GOAL], saw_web=False, site='antecedentes-gratis.com')
        self.assertIsNone(task)
        self.assertTrue(answer['_denied'])
        answer, task = document_tool.call(self.viewer(), [GOAL], saw_web=True, site=GOV)
        self.assertIsNone(task)
        answer, task = document_tool.call(self.viewer(), [GOAL], saw_web=False, site='antecedentes.policia.gov.co')
        self.assertTrue(answer['ok'])
        self.assertEqual((task.kind, task.goal), ('document', GOAL))


class VendorCopyTests(StepBase):
    def test_what_a_document_session_downloaded_is_purged_after_it_ends(self):
        self.vendor.create_profile.return_value = 'profile-gov'
        self.vendor.open.return_value = browsers.Session('s-9', 'wss://b', timezone.now() + timedelta_minutes(20))
        task = self.step(self.make_task(kind='document', goal=GOAL, site=GOV, country='', state='queued',
                                        session_id='', connect_url='', session_expires_at=None))
        self.assertEqual(task.order['vendor_sessions'], ['s-9'])
        AgentTask.objects.filter(pk=task.pk).update(state='cancelled', reason='cancelled')
        self.vendor.downloads.return_value = [{'id': 'd-7', 'name': 'x.pdf', 'size': 1, 'mime': '', 'at': ''}]
        service._sweep()
        self.vendor.downloads.assert_any_call('s-9')
        self.vendor.delete_download.assert_called_once_with('d-7')
        task.refresh_from_db()
        self.assertEqual(task.order['vendor_sessions'], ['s-9'])   # a late file may still land: looked at again
        # Settled and empty: forgotten.
        self.vendor.downloads.return_value = []
        AgentTask.objects.filter(pk=task.pk).update(updated_at=timezone.now() - timedelta_minutes(30))
        service._sweep()
        task.refresh_from_db()
        self.assertEqual(task.order['vendor_sessions'], [])

    def test_a_failed_listing_keeps_the_sessions_for_the_next_sweep(self):
        task = self.make_task(kind='document', goal=GOAL, site=GOV, country='', state='stopped',
                              order={'vendor_sessions': ['s-1']})
        AgentTask.objects.filter(pk=task.pk).update(updated_at=timezone.now() - timedelta_minutes(30))
        self.vendor.downloads.side_effect = browsers.BrowserUnavailable('down')
        service._sweep()
        task.refresh_from_db()
        self.assertEqual(task.order['vendor_sessions'], ['s-1'])

    def test_retention_keeps_what_is_still_to_purge(self):
        task = self.make_task(kind='document', goal=GOAL, site=GOV, country='', state='stopped',
                              order={'vendor_sessions': ['s-1'], 'start': HOME})
        self.vendor.downloads.side_effect = browsers.BrowserUnavailable('down')
        self.user.is_active = False
        self.user.save()
        service._sweep()
        task.refresh_from_db()
        self.assertEqual((task.goal, task.order), ('', {'vendor_sessions': ['s-1']}))
