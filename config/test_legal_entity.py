from django.test import RequestFactory, SimpleTestCase

from config.views import deletion_view, llms_txt, privacy_view, terms_view
from users.legal.entity import CONFIO_LEGAL_ENTITY as entity


class PublicEntityTests(SimpleTestCase):
    def test_documents_and_site_guidance_identify_the_same_operator(self):
        for route, view in (('/terms', terms_view), ('/privacy', privacy_view),
                            ('/deletion', deletion_view), ('/llms.txt', llms_txt)):
            with self.subTest(route=route):
                body = view(RequestFactory().get(route)).content.decode()
                self.assertIn(entity['name'], body)
                self.assertIn(entity['folio'], body)
                if route != '/llms.txt':
                    self.assertIn(entity['address'], body)
                if route == '/terms':
                    self.assertIn('cUSD es un token emitido por ' + entity['name'], body)
