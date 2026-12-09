"""Review 2026-12-09, evening.

- Dirleu asked for an hour how to sell his mini subwoofers abroad (Tiendanube, Donweb, a payment link, a form for
  the shipping address). Six answers came with a card for a Confío screen none of them named: Descubrir, Acciones
  twice, Preventa, Inicio and Recargar. The loose card pass runs on «formulario» or «tarjeta», and those words were
  about his own store.
"""
from unittest.mock import patch

from django.test import SimpleTestCase

from .engine import _screens_named
from . import test_review31 as loose  # a module import: its tests are not found again here

DIRLEU = [
    ('La primera es instalar WordPress con WooCommerce en tu mismo hosting de Donweb. Con eso ya tienes el carrito, '
     'el formulario para pedir la dirección completa de envío y la opción de sumar el costo de FedEx por zona.',
     'stocks'),
    ('Para cobrar y pedir la dirección, puedes incrustar un botón de compra o un formulario simple donde carguen su '
     'dirección completa y al enviar los lleve directo al link de pago con tarjeta.', 'presale'),
    ('En el botón de compra de cada producto, pon un link de pago con formulario de dirección o el Buy Button de '
     'Shopify, sin obligarlo a registrarse.', 'home'),
    ('Para no perder la dirección de envío, pon un formulario corto antes del pago donde carguen nombre, dirección '
     'completa, país y teléfono.', 'top_up'),
    ('El límite está en las ventas a EE.UU. y Europa: las pasarelas locales no suelen procesar tarjetas extranjeras '
     'en dólares con facilidad.', 'discover'),
]


class LoosePassNamedScreenTests(SimpleTestCase):
    def run_pass(self, reply, destination):
        case = loose.LoosePromiseTests()
        return case.run_pass(reply, loose.model_says('navigate', destination=destination))

    def test_dirleus_replies_get_no_card(self):
        for reply, destination in DIRLEU:
            post, run_tool = self.run_pass(reply, destination)
            post.assert_called_once()  # the pass ran and picked a card; the card is what goes
            run_tool.assert_not_called()

    def test_a_card_the_reply_names_stays(self):
        for reply, destination in (
                ('Escribe el monto en el formulario de Recargar y elige cómo pagar.', 'top_up'),
                ('Completa el formulario en Verificación con tu documento.', 'verification'),
                ('Te abro la pantalla para retirar; ahí completas el formulario.', 'withdraw')):
            _post, run_tool = self.run_pass(reply, destination)
            run_tool.assert_called_once()
            self.assertEqual(run_tool.call_args.args[2], 'navigate')

    def test_a_form_is_not_limited(self):
        case = loose.LoosePromiseTests()
        _post, run_tool = case.run_pass(DIRLEU[3][0], loose.model_says('ask_details', form='topup'))
        run_tool.assert_called_once()
        self.assertEqual(run_tool.call_args.args[2:], ('ask_details', {'form': 'topup'}))

    def test_noels_form_promise_still_gets_its_card_when_no_form_is_offered(self):
        # «recarga» names Recargar: with no form on offer, the card is what keeps the promise.
        _post, run_tool = self.run_pass(loose.NOEL, 'top_up')
        run_tool.assert_called_once()

    def test_inicio_is_the_chat_itself_there(self):
        _post, run_tool = self.run_pass('Vuelve a Inicio y completa el formulario.', 'home')
        run_tool.assert_not_called()
        self.assertEqual(_screens_named('Vuelve a Inicio.', home_chat=False), {'home'})

    def test_what_counts_as_named(self):
        self.assertEqual(_screens_named('Ve a Recibir → Avanzado.'), {'receive'})
        self.assertEqual(_screens_named('Abre la lista de acciones o la Preventa.'), {'stocks', 'presale'})
        self.assertEqual(_screens_named('Te abro la pantalla para recargar.'), {'top_up'})
        self.assertEqual(_screens_named('Arma una tienda en Shopify con un formulario de dirección.'), set())
        self.assertEqual(_screens_named('Completa el formulario de Cobrar.'), {'charge'})
        self.assertEqual(_screens_named('En Mi tienda completas el formulario del producto.'), {'my_store'})
        self.assertEqual(_screens_named('el formulario para crear tu recarga'), {'top_up'})
        for reply, _destination in DIRLEU:
            self.assertEqual(_screens_named(reply), set(), reply)
