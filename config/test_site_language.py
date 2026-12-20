from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from config.views import deletion_view, index, privacy_view, terms_view, visitor_language


def _get(path, accept=None, cookie=None):
    headers = {'HTTP_ACCEPT_LANGUAGE': accept} if accept else {}
    request = RequestFactory().get(path, **headers)
    if cookie:
        request.COOKIES['confio_lang'] = cookie
    return request


class VisitorLanguageTests(SimpleTestCase):
    def test_language_link_then_choice_then_browser(self):
        self.assertEqual(visitor_language(_get('/pt', accept='es-AR')), 'pt')
        self.assertEqual(visitor_language(_get('/pt/', accept='en-US')), 'pt')
        self.assertEqual(visitor_language(_get('/?lang=pt', accept='es-AR', cookie='es')), 'pt')
        self.assertEqual(visitor_language(_get('/', accept='es-AR', cookie='pt')), 'pt')
        self.assertEqual(visitor_language(_get('/', accept='pt-BR,pt;q=0.9')), 'pt')
        self.assertEqual(visitor_language(_get('/', accept='es-VE')), 'es')
        self.assertEqual(visitor_language(_get('/', accept='en-US')), 'en')
        # Link-preview crawlers send no Accept-Language: Spanish, as before.
        self.assertEqual(visitor_language(_get('/')), 'es')
        # Unknown values are ignored.
        self.assertEqual(visitor_language(_get('/?lang=xx', accept='es', cookie='zz')), 'es')
        # /ptx is not the Portuguese home page.
        self.assertEqual(visitor_language(_get('/ptx', accept='es')), 'es')


class PortugueseHomePageTests(SimpleTestCase):
    def test_pt_home_page_meta(self):
        body = index(_get('/pt')).content.decode()
        self.assertIn('<html lang="pt-BR">', body)
        self.assertIn('<title>Confío: peça e pronto</title>', body)
        self.assertIn('content="pt_BR"', body)
        self.assertIn('og:url" content="https://confio.lat/pt"', body)
        self.assertIn('Você aprova cada passo.', body)
        self.assertIn('rel="alternate" hreflang="pt-BR" href="https://confio.lat/pt"', body)
        self.assertIn('rel="alternate" hreflang="es" href="https://confio.lat/"', body)

    def test_spanish_home_page_is_unchanged_and_points_at_pt(self):
        body = index(_get('/', accept='es-AR')).content.decode()
        self.assertIn('<html lang="es">', body)
        self.assertIn('<title>Confío: pedíselo y listo</title>', body)
        self.assertIn('og:url" content="https://confio.lat/"', body)
        self.assertIn('rel="alternate" hreflang="pt-BR" href="https://confio.lat/pt"', body)

    def test_responses_vary_by_language(self):
        response = index(_get('/', accept='es'))
        self.assertIn('Accept-Language', response['Vary'])
        self.assertIn('Cookie', response['Vary'])
        self.assertIn('Cookie', terms_view(_get('/terms', accept='es'))['Vary'])

    def test_other_routes_carry_no_hreflang(self):
        body = index(_get('/verify/abc', accept='pt-BR')).content.decode()
        self.assertIn('<html lang="pt-BR">', body)
        self.assertNotIn('rel="alternate"', body)


class PortugueseLegalPageTests(SimpleTestCase):
    def test_spanish_by_default(self):
        body = terms_view(_get('/terms', accept='es-AR')).content.decode()
        self.assertIn('<html lang="es">', body)
        self.assertIn('<h1>Términos de Servicio</h1>', body)
        self.assertIn('← Volver a Confío', body)

    def test_portuguese_chrome_when_translation_is_served(self):
        def fake_localized(document, doc_type, language):
            self.assertEqual(language, 'pt')
            translated = dict(document)
            translated['sections'] = [{'title': 'Sobre esta tradução', 'content': 'prevalece a versão em espanhol'}]
            return translated, 'pt'

        for view, path, heading in ((terms_view, '/terms', 'Termos de Serviço'),
                                    (privacy_view, '/privacy', 'Política de Privacidade'),
                                    (deletion_view, '/deletion', 'Exclusão de Dados')):
            with self.subTest(path=path), patch('users.legal.translations.localized', fake_localized):
                body = view(_get(path, accept='es-AR', cookie='pt')).content.decode()
                self.assertIn('<html lang="pt-BR">', body)
                self.assertIn(f'<h1>{heading}</h1>', body)
                self.assertIn('prevalece a versão em espanhol', body)
                self.assertIn('href="/pt">← Voltar ao Confío', body)

    def test_spanish_when_translation_is_not_served(self):
        with patch('users.legal.translations.localized', lambda d, t, l: (d, 'es')):
            body = privacy_view(_get('/privacy?lang=pt')).content.decode()
        self.assertIn('<html lang="es">', body)
        self.assertIn('<h1>Política de Privacidad</h1>', body)
