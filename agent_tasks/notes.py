"""What a task says in the assistant thread. Written by code, never by a model."""
import logging
import re

logger = logging.getLogger(__name__)

STARTED = 'Voy a buscarlo en {site}.'
# {pay}, {qr}, {paste} and {vouches} are the country's rail (countries.py).
CARRY_ON = (' Desde ahí sigue tú con la compra: elige {pay}, confirma el pedido y, con {qr} en pantalla, '
            'toca "Ya terminé".')
NEEDS_PERSON = {
    # What is true (vault.py): kept, encrypted, used only to sign in there, and theirs to delete.
    'login': ('Para comprar en {site} necesito entrar con tu cuenta de esa tienda. Escríbela en la tarjeta: se '
              'guarda cifrada y solo se usa para iniciar sesión ahí. Puedes borrarla cuando quieras en «Tiendas '
              'con tu sesión».'),
    'login_again': '{site} no me dejó entrar con esos datos. Revísalos y escríbelos otra vez.',
    'otp': '{site} te envió un código de verificación. Escríbelo en la tarjeta.',
    # {{item}} and {{total}} are the order's (operate._order).
    # Fixed words: what the store wrote (the item, the total) is shown only on the card.
    # A request about an order already placed (manage.py), named and approved before it is sent.
    'act': 'En {site} está lista tu solicitud: «{{what}}». ¿La envío?',
    # A reservation (reserve.py): the booking, and before it the guest's details, each approved first.
    'book': 'En {site} está lista tu reserva: «{{what}}». No pide tarjeta. ¿La confirmo?',
    'approve_booking': ('Tu reserva en {site} está lista, a pagar con {pay}. Revísala en la tarjeta y confírmala: la '
                        'hago y la pago yo.'),
    'approve_booking_manual': ('Tu reserva en {site} está lista. Esta vez no puedo pagarla yo: cuando la haga, te '
                               'muestro {qr} y la pagas tú desde tu banco con {pay}. Si puedes pagarla así, '
                               'confírmala en la tarjeta.'),
    # paywall_line(task) follows both 'subscribe' notes: free, and who invites them.
    'subscribe_booking': ('Tu reserva en {site} está lista. Para que la haga y la pague yo, abre tu Cuenta inteligente '
                          'y vuelve aquí para confirmarla.'),
    'book_again': ('Ya presioné «{{button}}» una vez en {site} y ahora pide confirmar otra vez: «{{what}}». Revisa que '
                   'no sea una segunda reserva. ¿La confirmo?'),
    'guest': 'Para reservar en {site} necesito escribir tus datos en su formulario (los ves en la tarjeta). ¿Los escribo?',
    # The click judge could not tell: never a dead end, the person says yes or no.
    'step': '{site} pide «{{step}}» para seguir. No sé si conviene: ¿lo hago?',
    'approve': 'Tu pedido en {site} está listo, a pagar con {pay}. Revísalo en la tarjeta y confírmalo: lo hago yo.',
    # Not a Cuenta inteligente subscriber (spec decision 37): the priced order, and the way to have it bought.
    'subscribe': ('Tu pedido en {site} está listo. Para que lo compre y lo pague yo, abre tu Cuenta inteligente y '
                  'vuelve aquí para confirmarlo.'),
    # Confío cannot pay this one: said before they confirm, so nobody orders what they cannot pay.
    'approve_manual': ('Tu pedido en {site} está listo. Esta vez no puedo pagarlo yo: cuando lo haga, te muestro '
                       '{qr} y lo pagas tú desde tu banco con {pay}. Si puedes pagarlo así, confírmalo en la '
                       'tarjeta y lo hago.'),
    'captcha': '{site} pide comprobar que eres una persona. Eso lo haces tú.',
    'choose': 'Encontré estas opciones en {site}. Elige una y yo sigo.',
    # The person asked for another delivery address on the order card: their saved ones at the store.
    'address': '¿A cuál de tus direcciones guardadas en {site} lo envío? Elige una y te muestro el pedido otra vez.',
    # The store asks for a delivery address and has none saved: the person writes one on the card.
    'address_new': '{site} pide una dirección de envío. Escríbela en la tarjeta y la agrego por ti.',
    'details': '{site} pide datos que solo escribes tú.' + CARRY_ON,
    'choice': 'Hay algo que debes elegir tú en {site}.' + CARRY_ON,
    'consent': '{site} pide aceptar condiciones. Eso lo decides tú.' + CARRY_ON,
    'checkout': ('Te toca en {site}: revisa el producto, la cantidad y la dirección, elige {pay} y confirma el pedido. '
                 'Con {qr} a la vista, toca "Ya terminé": lo leo de la pantalla y te preparo el pago.'),
    'code': ('No vi {qr} completo en la pantalla. Muévela hasta que se vea todo y toca "Ya terminé". Si no '
             'aparece, {paste}.'),
    'several': ('Veo más de un dato de pago posible en la pantalla (dos QR, un QR distinto del código escrito al '
                'lado, uno pequeño como una foto de producto, o dos cuentas o montos), y no elijo por ti. Deja a la '
                'vista solo {qr} de tu pedido y toca "Ya terminé".'),
    'unsigned': ('A quien cobra ese QR no lo respalda una institución de pago conocida, así que no lo leo de la '
                 'pantalla. Si es el de tu pedido, {paste}: lo reviso contigo.'),
    'screen': ('No pude ver bien la pantalla. Vuelve a abrirla, cierra cualquier mensaje de {site} encima y, con el QR '
               'quieto y entero, toca "Ya terminé".'),
    'offsite': ('Esa pantalla no es de {site} (una página de pago la puede crear cualquiera), así que no leo su QR. '
                'Vuelve al pedido en la tienda y toca "Ya terminé", o {paste}.'),
    'retry': 'No pude preparar el pago ahora. Deja el QR en pantalla y toca "Ya terminé" en un momento.',
    # A government site's sign-in (documents.py): hers, on the screen; nothing is typed for her nor kept.
    'gov_login': ('{site} pide que inicies sesión. Hazlo tú en la pantalla (tu contraseña no la veo ni la guardo) y '
                  'toca "Ya está"; yo sigo desde ahí.'),
    'code_refused': ('No pude prepararte el pago con el código de {site}. Puedes intentarlo otra vez con "Ya terminé" '
                     'o {paste}.'),
}
MAYBE_NOT_ADDED = ' Puede que no se haya agregado al carrito: si no está, agrégalo tú.'
# Confío cannot pay this country's code now (QR Bolivia off): the order is placed and the person pays it.
PAYMENT_MANUAL = ('Tu pedido en {site} está hecho. Abajo tienes {qr} tal como lo muestra la tienda: págalo tú '
                  'desde la app de tu banco. Nadie en Confío verificó a quién pertenece la cuenta: antes de pagar '
                  'revisa que sea la tienda y que el monto sea {{total}}.')
# After it, when a local account would let Confío pay the next one.
OPEN_ACCOUNT = ' Si abres tu cuenta local en Confío, la próxima vez lo pago yo.'
PAYMENT_READY = ('Preparé el pago con {qr} que se veía en {site}. {vouches} Antes de pagar revisa que el monto y el '
                 'cobro sean los de tu pedido.')
# An order already placed (manage.py).
MANAGED = 'Esto muestra {site}: {{text}}'
SENT = 'Envié tu solicitud en {site}; revísala en tus pedidos de {site}.'
BOOKED = 'Envié tu reserva en {site}.'
# How a reservation ended when it did not end well (reserve.py): never "compra tú", never that it was booked.
RESERVE_ENDED = 'No pude hacer la reserva en {site} y no reservé nada.'
RESERVE_STOPPED = {
    'needs_card': ('{site} pide una tarjeta para esta reserva y yo no uso tarjetas, así que no reservé nada. Si '
                   'quieres, le escribo al lugar por WhatsApp para reservar sin tarjeta.'),
    # Found, and Confío cannot pay it there (reserve.py cannot_pay): what it found, as with a store it cannot pay.
    'options': ('Esto encontré en {site}: {{text}} Para reservar ahí hay que pagar de una forma que todavía no '
                'puedo usar por ti (como una tarjeta), así que no reservé nada. Puedes reservarlo tú directamente en '
                '{site} o, si quieres, le escribo al lugar por WhatsApp.'),
    'blocked': ('{site} no acepta que un asistente reserve ahí, así que paré y no reservé nada. Si quieres, dime otro '
                'sitio o le escribo al lugar por WhatsApp.'),
    'captcha_app': ('{site} pide comprobar que eres una persona, y esta versión de Confío todavía no puede mostrarte '
                    'esa pantalla. No reservé nada. Si quieres, dime otro sitio o le escribo al lugar por WhatsApp.'),
    'no_rail': ('Encontré disponibilidad en {site}, pero todavía no puedo pagar reservas de {{country}}, así que no '
                'reservé nada. Puedes reservarlo tú directamente en {site}.'),
    'cannot_pay': 'Ahora no puedo pagar una reserva así desde tu cuenta, así que no reservé nada.',
    # Paid now (reserve.pay): pressed, so a booking may exist and wait for its payment.
    'unpaid': ('Hice la reserva en {site}, pero no pude preparar su pago desde aquí. Puede estar esperando el pago: '
               'revísala en {site} o en tu correo antes de reservar otra vez.'),
    'request_unclear': ('Envié tu reserva en {site}, pero no alcancé a ver su confirmación. Revisa tu correo antes '
                        'de reservar otra vez.'),
    'declined': 'Listo, no reservé nada en {site}.',
    'not_found': 'No encontré disponibilidad para lo que pediste en {site}.',
    # Venezuela (pagomovil.py), before anything was paid.
    'payer_data': ('{site} pide, para confirmar un pago por Pago Móvil, datos de quien paga (su teléfono, banco o '
                   'cédula) u otros que no sean la referencia, y Confío todavía no puede dárselos. No pagué ni '
                   'reservé nada. Puedes reservarlo tú directamente en {site}.'),
    'pay_unread': ('No pude leer con seguridad los datos de Pago Móvil de {site} para tu reserva, así que no pagué '
                   'ni reservé nada.'),
}
# How a request ended when it did not end well: never purchase words ("compra tú"), never "nothing happened"
# after it was sent.
MANAGE_CAPTCHA = ('{site} pide comprobar que eres una persona y no pude pasar de ahí. No envié ninguna solicitud. Puedes '
                  'revisarlo en tus pedidos de {site}.')
MANAGE_ENDED = 'No pude terminarlo en {site} y no envié ninguna solicitud. Puedes revisarlo en tus pedidos de {site}.'
STOPPED = {
    'answered': 'Esto muestra {site}: {{text}}',
    'request_unclear': ('Envié tu solicitud en {site}, pero no alcancé a ver su resultado. Revísala en tus pedidos de '
                        '{site}; no la envíes otra vez sin revisar.'),
    'declined': 'Listo, no envié nada a {site}.',
    # The store refuses an automated browser, or keeps asking for proof of a person after they gave it.
    'blocked': ('{site} no acepta que un asistente compre ahí, así que paré y no insistí. Si quieres, lo busco en otra '
                'tienda: dime en cuál, o pídeme que lo busque en varias.'),
    # It asks for proof of a person, and this build cannot show them the store's screen.
    'captcha_app': ('{site} pide comprobar que eres una persona, y esta versión de Confío todavía no puede mostrarte '
                    'esa pantalla. Si quieres, lo busco en otra tienda: dime en cuál, o pídeme que lo busque en varias.'),
    'not_found': 'No encontré lo que pediste en {site}.',
    'no_payment': '{site} no parece aceptar {pay}, así que no seguí.',
    'out_of_stock': 'Lo que pediste no está disponible en {site}.',
    'cannot_do': 'No pude completarlo en {site}. Puedes comprar tú y, para pagarlo, {paste}.',
    'cannot_pay': 'Ahora no puedo pagar una compra así desde tu cuenta, así que no te pedí que la confirmaras.',
    'too_long': 'Me estaba tomando demasiado y lo detuve. Puedes comprar tú y, para pagarlo, {paste}.',
    'person_timeout': 'Se acabó el tiempo para continuar en {site}. Pídemelo otra vez cuando quieras.',
    'session_expired': 'Se cerró la sesión del navegador antes de terminar.',
    'busy': 'Ahora no puedo abrir el navegador. Inténtalo más tarde.',
    'error': 'Algo falló y lo detuve. Puedes pedírmelo otra vez.',
    'cancelled': 'Listo, lo cancelé.',
    'replaced': 'Dejé la compra en {site} para empezar la nueva.',
    'sign_in': 'No pude entrar a tu cuenta de {site}, así que no seguí. Pídemelo otra vez cuando quieras.',
    'unpaid': ('No pude preparar el pago de tu pedido en {site} desde aquí. Puede que el pedido haya quedado hecho '
               'y esté esperando el pago: revísalo en tus compras de {site}.'),
    'cancelled_ordered': ('Dejé de seguir esta compra. Puede que el pedido haya quedado hecho en {site}: revísalo en '
                          'tus compras de la tienda.'),
    'unavailable': 'Ahora no puedo abrir el navegador para comprar por ti. Pídemelo más tarde.',
    # Any store may be searched (founder, 2026-11-25); paying it is what depends on the country.
    'no_rail': ('Encontré lo que elegiste en {site}, pero todavía no puedo pagar tiendas de {{country}}, así que no '
                'lo compré. Puedes comprarlo tú directamente en {site}.'),
    'no_rail_store': ('Encontré lo que elegiste en {site}, pero todavía no puedo pagar en esta tienda, así que no '
                      'lo compré. Puedes comprarlo tú directamente en {site}.'),
    # Venezuela (pagomovil.py): a store that matches its Pago Móvil by the payer cannot be paid from Confío.
    'payer_data': ('{site} pide, para confirmar un pago por Pago Móvil, datos de quien paga (su teléfono, banco o '
                   'cédula) u otros que no sean la referencia, y Confío todavía no puede dárselos. No pagué nada ni '
                   'hice el pedido. Puedes comprarlo tú directamente en {site}.'),
    'pay_unread': ('No pude leer con seguridad los datos de Pago Móvil de {site} para tu pedido, así que no pagué '
                   'nada ni hice el pedido.'),
}
# A government document (documents.py): the same moments in its own words. Never "compra", never "pagar".
DOCUMENT_READY = 'Listo: aquí está tu {{name}} de {site}. Tócalo para abrirlo o compartirlo.'
DOCUMENT_WORDS = {
    STARTED: 'Voy a buscar tu documento en {site}.',
    NEEDS_PERSON['guest']: ('Para sacar tu documento en {site} necesito escribir tus datos en su formulario (los ves '
                            'en la tarjeta). ¿Los escribo?'),
    NEEDS_PERSON['captcha']: '{site} pide comprobar que eres una persona. Eso lo haces tú en la pantalla.',
}
DOCUMENT_STOPPED = {
    'document': DOCUMENT_READY,
    'answered': 'Esto muestra {site}: {{text}}',
    'declined': 'Listo, no escribí tus datos en {site} ni seguí con el documento.',
    'sign_in': ('{site} siguió pidiendo que inicies sesión, así que paré. Si quieres, inicia sesión tú en {site} y '
                'pídemelo otra vez.'),
    'not_found': 'No encontré ese documento en {site}.',
    'needs_payment': ('{site} cobra una tasa por ese documento, y eso no lo pago yo: lo puedes sacar tú en {site}.'),
    'needs_filing': ('Para ese documento {site} pide hacer un trámite o enviar una solicitud, y eso lo haces tú. No '
                     'envié nada.'),
    'site_down': '{site} no está funcionando ahora. Pídemelo otra vez más tarde.',
    'cannot_do': 'No pude sacar ese documento en {site}. No envié ni pagué nada.',
    'blocked': '{site} no acepta que un asistente entre por ti, así que paré y no insistí.',
    'captcha_app': ('{site} pide comprobar que eres una persona, y esta versión de Confío todavía no puede mostrarte '
                    'esa pantalla. Actualiza la app y pídemelo otra vez.'),
    'too_long': 'Me estaba tomando demasiado en {site} y lo detuve. No envié ni pagué nada.',
    'person_timeout': 'Se acabó el tiempo para seguir en {site}. Pídemelo otra vez cuando quieras.',
    'session_expired': 'Se cerró el navegador antes de terminar. Pídemelo otra vez cuando quieras.',
    'busy': 'Ahora no puedo abrir el navegador. Inténtalo más tarde.',
    'unavailable': 'Ahora no puedo abrir el navegador para buscar documentos. Pídemelo más tarde.',
    'error': 'Algo falló y lo detuve. Puedes pedírmelo otra vez.',
    'cancelled': 'Listo, lo cancelé.',
    'replaced': 'Dejé lo de {site} para empezar lo nuevo.',
}
# The same card as any task (the app draws a 'task' chip as PurchaseCard, which shows «Ver documento»).
DOCUMENT_ACTION = {'type': 'task', 'label': 'Ver documento'}
PUSH_DOCUMENT = {'person': 'Tu documento te espera', 'payment': 'Tu documento', 'check': 'Tu documento'}

COUNTRY_NAMES = {'AR': 'Argentina', 'BO': 'Bolivia', 'BR': 'Brasil', 'CL': 'Chile', 'CO': 'Colombia', 'CR': 'Costa Rica',
                 'EC': 'Ecuador', 'ES': 'España', 'GT': 'Guatemala', 'MX': 'México', 'PA': 'Panamá', 'PE': 'Perú',
                 'PY': 'Paraguay', 'DO': 'República Dominicana', 'SV': 'El Salvador', 'US': 'Estados Unidos',
                 'UY': 'Uruguay', 'VE': 'Venezuela'}
# The reasons a give-up names in its own words; anything else ends as before.
WHY_REASONS = frozenset({'cannot_do', 'not_found', 'no_payment', 'out_of_stock'})
_WHY_DROP = re.compile(r'(https?://\S+|www\.\S+|\b[\w.-]+\.(com|net|org|ly|io|me|co|mx|br|ar|ve|bo|pe|cl|app|link)\b\S*'
                       r'|[\w.+-]+@[\w-]+\.[\w.]+|@\w+|\+?\d[\d\s().-]{6,}\d|[<>*_`#\[\]]+)', re.I)


def reason_text(text):
    """The agent's few words on why it stopped, safe to show: no link, address, handle, phone or markup (a
    seller writes on the pages it read), one line, short. '' when nothing readable is left."""
    text = ' '.join(_WHY_DROP.sub(' ', str(text or '')).split()).strip(' .,;:-')
    return text[:140] if re.search(r'[a-záéíóúñ]{3}', text, re.I) else ''
# After the hand-over, nothing may suggest there is no order.
AFTER_CHECKOUT = (' Si ya confirmaste el pedido, sigue en tus compras de {site}: para pagarlo, {paste}.')
TASK_ACTION = {'type': 'task', 'label': 'Ver la compra'}
PUSH = {'person': 'Tu compra te espera', 'payment': 'Revisa tu pago', 'check': 'Revisa tu compra'}
PUSH_BOOKING = {'person': 'Tu reserva te espera', 'payment': 'Revisa el pago de tu reserva', 'check': 'Revisa tu reserva'}


def balance_line(task):
    """' Tienes US$… en dólares para pagarlo.' at the checkout, or '' when unknown."""
    from payment_accounts.shortfall import dollars_held, usd
    held = dollars_held(task.account)
    if held is None:
        return ''
    return (f' Tienes {usd(held, down=True)} en dólares. El pago se cobra en dólares con su comisión: si no '
            'te alcanza, te lo diré antes de pagar.')


def shortfall_line(task, intent):
    """' Te faltan US$…: recarga…' when the dollars held do not cover the card,
    or ''. Advisory: the card stays, the order stays open at the store."""
    from payment_accounts.shortfall import shortfall, usd
    total = getattr(intent, 'total_usd', None)
    missing = shortfall(task.account, total) if total is not None else None
    if missing is None:
        return ''
    return (f' Tu saldo en dólares no alcanza: te faltan {usd(missing)}. Recarga y vuelve a «Revisar y pagar» '
            'antes de que venza el pago en la tienda.')


def stopped_text(task, reason):
    if getattr(task, 'kind', 'buy') == 'document':
        text = DOCUMENT_STOPPED.get(reason, DOCUMENT_STOPPED['cannot_do'])
        order = task.order or {}
        name = (order.get('document') or {}).get('name') or 'documento'
        return say(text, task).replace('{name}', name).replace('{text}', str(order.get('answer') or '')[:600])
    if getattr(task, 'kind', 'buy') == 'reserve':
        submitted = (task.order or {}).get('submitted')
        order = task.order or {}
        if task.phase == 'report':
            # Paid by Pago Móvil and not reported to the site: what reports it (pagomovil.py).
            return paid_words(task, REPORT_UNCLEAR if (order.get('report') or {}).get('pressed') else REPORT_FAILED)
        if order.get('pay_first') and task.phase == 'paying':
            return say(STORE_UNPAID if order.get('unpaid_why') else PAY_FIRST_NOT_PAID, task)
        if reason == 'answered':
            text = STOPPED['answered']
        elif task.checkout_at:
            text = RESERVE_STOPPED['unpaid']   # paid now and pressed: a booking may wait for its payment
        elif reason == 'needs_card' and (task.order or {}).get('answer'):
            text = RESERVE_STOPPED['options']
        elif submitted:
            text = RESERVE_STOPPED['request_unclear']   # sent: never "nothing was booked"
        else:
            text = RESERVE_STOPPED.get(reason, RESERVE_ENDED)
            why = str((task.order or {}).get('why') or '') if reason in ('cannot_do', 'not_found') else ''
            if why:
                text = text.rstrip(' .') + '. Motivo: ' + why.replace('{', '(').replace('}', ')') + '.'
        return say(text, task).replace('{text}', str((task.order or {}).get('answer') or '')).replace(
            '{country}', COUNTRY_NAMES.get(task.country or '', 'ese país'))
    if getattr(task, 'kind', 'buy') == 'manage':
        text = STOPPED[reason] if reason in ('answered', 'declined', 'request_unclear') else (
            MANAGE_CAPTCHA if reason == 'captcha_app' else MANAGE_ENDED)
        if (task.order or {}).get('submitted') and reason not in ('answered', 'declined'):
            text = STOPPED['request_unclear']   # sent: never "nothing happened"
        return say(text, task).replace('{text}', str((task.order or {}).get('answer') or ''))
    order = task.order or {}
    if task.phase == 'report':
        # Paid at the store and not reported: the person gets what reports it (pagomovil.py).
        return paid_words(task, REPORT_UNCLEAR if (order.get('report') or {}).get('pressed') else REPORT_FAILED)
    if order.get('pay_first') and task.phase == 'paying':
        # Venezuela: the order is placed only after it is paid, so none exists.
        return say(STORE_UNPAID if order.get('unpaid_why') else PAY_FIRST_NOT_PAID, task)
    if task.checkout_at:
        # The final button was pressed: whatever ended it, an order may exist. Never "compra tú".
        text = STOPPED['cancelled_ordered' if reason in ('cancelled', 'replaced') else 'unpaid']
    else:
        key = 'no_rail_store' if reason == 'no_rail' and not task.country else reason
        text = STOPPED.get(key, STOPPED['error'])
        why = str((task.order or {}).get('why') or '') if reason in WHY_REASONS else ''
        if why:
            text = text.rstrip() + ' Motivo: ' + why.replace('{', '(').replace('}', ')') + '.'
    return say(text, task).replace('{country}', COUNTRY_NAMES.get(task.country or '', 'ese país'))


def manual_text(task):
    """The note when the person pays it themselves: the amount, and the account that would let Confío pay it."""
    order = task.order or {}
    text = say(PAYMENT_MANUAL, task).replace('{total}', str(order.get('total') or ''))
    return text + (OPEN_ACCOUNT if order.get('offer') else '')


# An order placed on "Elegir" alone, within its top total (spec decision 42): said as it happens.
PLACED_BY_CAP = ('Estoy haciendo tu pedido en {site}: {{total}}, dentro del máximo que aprobaste al elegir '
                 '({{cap}}). Te aviso cuando la tienda lo confirme.')

# A purchase the person's Cuenta inteligente pays (spec decisions 38 to 41, account_pay.py). {{total}} is the
# store's total, {{usd}} the dollars the account pays for it, the 0.9% exit fee included.
PAID_BY_ACCOUNT = ('Tu Cuenta inteligente está pagando tu pedido en {site}: {{total}}, {{usd}} con la comisión '
                   'de salida de 0,9%, dentro de tu límite de «Compras con Confío IA». No tienes que firmar nada; '
                   'sigue el pago en tu actividad.')
PAID_BY_ACCOUNT_PUSH = 'Tu Cuenta inteligente está pagando tu pedido en {site}.'
# The order was reserved for the account to pay and the pull could not be sent: no money left.
ACCOUNT_NOT_PAID = ('No pude pagar tu pedido en {site} desde tu Cuenta inteligente y no salió dinero de ella. '
                    'Puede que el pedido esté hecho y esperando el pago: revísalo en tus compras de {site}.')
# Why the account cannot pay a purchase now (smart_account.purchases.Standing), for the order card and the
# assistant. {{gross}}: the purchase with its exit fee; {{room}}/{{cap}}: the period's room and cap;
# {{short}}: what the account lacks; {{offer}}: what is offered to move (more than this purchase).
ACCOUNT_PAY = {
    'no_rule': ('Para que pague tus compras desde tu Cuenta inteligente, activa «Compras con Confío IA»: hasta '
                'US$200 cada 28 días, lo firmas una vez con Confío Face y puedes cambiar el límite.'),
    'move': ('A tu Cuenta inteligente le faltan {{short}} para este pedido ({{gross}} con la comisión de salida). '
             'Mueve {{offer}} de tu cuenta personal a tu Cuenta inteligente con Confío Face y lo pago desde ahí.'),
    'topup': ('Ni tu Cuenta inteligente ni tu cuenta personal tienen {{gross}} para este pedido. Recarga dólares '
              'y pásalos a tu Cuenta inteligente: lo pago desde ahí.'),
    'cap': ('Este pedido ({{gross}} con la comisión de salida) pasa tu límite de «Compras con Confío IA» para '
            'estos 28 días: te quedan {{room}} de {{cap}}. Si quieres, cambia el límite con Confío Face.'),
    # Their Cuenta inteligente lapsed (a payment due) or is not active: theirs to renew.
    'renew': ('Tu Cuenta inteligente no está al día o no está activa, así que no puede pagar este pedido. '
              'Ponla al día y lo pago desde ahí.'),
}
# The purchase spender is not allowed right now (Confío's gap, ops were told): nothing paid, said plainly.
ACCOUNT_PAUSED = ('Ahora no puedo pagar compras desde tu Cuenta inteligente, así que no pagué tu pedido en {site} y '
                  'no salió dinero. Puede que el pedido esté hecho y esperando el pago: revísalo en tus compras de '
                  '{site}.')
# A purchase waiting for the account (account_pay.wait): never paid from the personal wallet (founder, 2026-11-24).
# {{hours}}: AGENT_TASKS_ACCOUNT_WAIT_HOURS.
ACCOUNT_WAIT_TAIL = (' Tu pedido espera sin pagarse hasta {{hours}} horas; no lo pago desde tu cuenta personal. '
                     'Cuando lo hagas, toca «Ya lo hice: pagar».')
# The person said they had done it, and the account still cannot pay it.
ACCOUNT_STILL = 'Todavía no puedo pagarlo desde tu Cuenta inteligente. '
# The lock screen: no figures there.
ACCOUNT_WAIT_PUSH = 'Tu pedido en {site} espera a tu Cuenta inteligente.'
# The wait ran out (AGENT_TASKS_ACCOUNT_WAIT_HOURS): the order exists at the store, unpaid.
ACCOUNT_WAIT_EXPIRED = ('Dejé de esperar a tu Cuenta inteligente para pagar tu pedido en {site}, y no salió dinero '
                        'de ninguna de tus cuentas. El pedido quedó hecho en {site} sin pagar: revísalo en tus compras '
                        'de la tienda.')
# The chain or a provider could not be read, a few times: nothing paid, said plainly.
ACCOUNT_UNREAD = ('No pude confirmar que tu Cuenta inteligente pudiera pagar tu pedido en {site}, así que no lo pagué '
                  'y no salió dinero. Puede que el pedido esté hecho y esperando el pago: revísalo en tus compras de '
                  '{site}.')
# Venezuela: paid by Pago Móvil BEFORE the order exists (pagomovil.py). {{reference}}, {{amount}} (bolívares),
# {{date}} and {{payee}} (the store's bank, phone and cédula or RIF) are the payment's.
PAY_FIRST_NOT_PAID = 'No pagué tu pedido en {site} por Pago Móvil y no lo hice en la tienda: no salió dinero de tu cuenta.'
STORE_UNPAID = ('El pago por Pago Móvil a {site} no se completó, así que no hice el pedido en la tienda. Lo que se '
                'haya tomado de tu Cuenta inteligente para pagarlo vuelve a ella: revísalo en tu actividad.')
PAID_REPORTING = ('Pagué {{amount}} por Pago Móvil a {site} (referencia {{reference}}). Ahora le paso la referencia '
                  'a la tienda para que haga tu pedido.')
REPORTED = 'Tu pedido en {site} está hecho: la tienda recibió la referencia {{reference}} de tu pago por Pago Móvil.'
REPORTED_PUSH = 'Tu pedido en {site} está hecho.'
REPORT_FAILED = ('Pagué tu pedido en {site} por Pago Móvil, pero no pude pasarle la referencia a la tienda. '
                 'Repórtalo tú en {site} con estos datos: referencia {{reference}}, {{amount}} pagados el {{date}} '
                 'a {{payee}}. El equipo de Confío ya está al tanto.')
REPORT_UNCLEAR = ('Pagué tu pedido en {site} por Pago Móvil y le envié la referencia, pero no vi que la tienda lo '
                  'confirmara. Revisa tus pedidos en {site}; si no aparece, repórtalo con estos datos: referencia '
                  '{{reference}}, {{amount}} pagados el {{date}} a {{payee}}. El equipo de Confío ya está al tanto.')

# A booking paid by Pago Móvil before it exists (reserve.pay → pagomovil.pay_first): the same notes, said as one.
BOOKING_WORDS = {
    PAY_FIRST_NOT_PAID: 'No pagué tu reserva en {site} por Pago Móvil y no la hice: no salió dinero de tu cuenta.',
    STORE_UNPAID: ('El pago por Pago Móvil a {site} no se completó, así que no hice la reserva. Lo que se haya tomado '
                   'de tu Cuenta inteligente para pagarla vuelve a ella: revísalo en tu actividad.'),
    PAID_REPORTING: ('Pagué {{amount}} por Pago Móvil a {site} (referencia {{reference}}). Ahora le paso la referencia '
                     'al sitio para que haga tu reserva.'),
    REPORTED: 'Tu reserva en {site} está hecha: el sitio recibió la referencia {{reference}} de tu pago por Pago Móvil.',
    REPORTED_PUSH: 'Tu reserva en {site} está hecha.',
    REPORT_FAILED: ('Pagué tu reserva en {site} por Pago Móvil, pero no pude pasarle la referencia al sitio. Repórtala '
                    'tú en {site} con estos datos: referencia {{reference}}, {{amount}} pagados el {{date}} a '
                    '{{payee}}. El equipo de Confío ya está al tanto.'),
    PAID_BY_ACCOUNT: ('Tu Cuenta inteligente está pagando tu reserva en {site}: {{total}}, {{usd}} con la comisión '
                      'de salida de 0,9%, dentro de tu límite de «Compras con Confío IA». No tienes que firmar nada; '
                      'sigue el pago en tu actividad.'),
    PAID_BY_ACCOUNT_PUSH: 'Tu Cuenta inteligente está pagando tu reserva en {site}.',
    ACCOUNT_NOT_PAID: ('No pude pagar tu reserva en {site} desde tu Cuenta inteligente y no salió dinero de ella. '
                       'Puede que la reserva esté hecha y esperando el pago: revísala en {site} o en tu correo.'),
    ACCOUNT_PAUSED: ('Ahora no puedo pagar desde tu Cuenta inteligente, así que no pagué tu reserva en {site} y no '
                     'salió dinero. Puede que la reserva esté hecha y esperando el pago: revísala en {site} o en tu '
                     'correo.'),
    ACCOUNT_WAIT_TAIL: (' Tu reserva espera sin pagarse hasta {{hours}} horas; no la pago desde tu cuenta personal. '
                        'Cuando lo hagas, toca «Ya lo hice: pagar».'),
    ACCOUNT_WAIT_PUSH: 'Tu reserva en {site} espera a tu Cuenta inteligente.',
    ACCOUNT_WAIT_EXPIRED: ('Dejé de esperar a tu Cuenta inteligente para pagar tu reserva en {site}, y no salió dinero '
                           'de ninguna de tus cuentas. Puede que la reserva haya quedado hecha sin pagar: revísala en '
                           '{site} o en tu correo.'),
    ACCOUNT_UNREAD: ('No pude confirmar que tu Cuenta inteligente pudiera pagar tu reserva en {site}, así que no la '
                     'pagué y no salió dinero. Puede que la reserva esté hecha y esperando el pago: revísala en {site} '
                     'o en tu correo.'),
    REPORT_UNCLEAR: ('Pagué tu reserva en {site} por Pago Móvil y le envié la referencia, pero no vi que el sitio la '
                     'confirmara. Revisa tu correo o tus reservas en {site}; si no aparece, repórtala con estos datos: '
                     'referencia {{reference}}, {{amount}} pagados el {{date}} a {{payee}}. El equipo de Confío ya '
                     'está al tanto.'),
}

# Venezuela pays a booking before it exists: when it was not paid, nothing was booked either.
_NOT_BOOKED = ' No hice la reserva: Venezuela se paga antes de reservar.'
PAY_FIRST_BOOKING = {
    ACCOUNT_NOT_PAID: 'No pude pagar tu reserva en {site} desde tu Cuenta inteligente y no salió dinero de ella.' + _NOT_BOOKED,
    ACCOUNT_PAUSED: ('Ahora no puedo pagar desde tu Cuenta inteligente, así que no pagué tu reserva en {site} y no '
                     'salió dinero.' + _NOT_BOOKED),
    ACCOUNT_WAIT_EXPIRED: ('Dejé de esperar a tu Cuenta inteligente para pagar tu reserva en {site}, y no salió dinero '
                           'de ninguna de tus cuentas.' + _NOT_BOOKED),
    ACCOUNT_UNREAD: ('No pude confirmar que tu Cuenta inteligente pudiera pagar tu reserva en {site}, así que no la '
                     'pagué y no salió dinero.' + _NOT_BOOKED),
}


def _ves(value):
    try:
        from decimal import Decimal
        figure = f'{Decimal(str(value)):,.2f}'
    except Exception:  # noqa: BLE001
        return f'Bs. {value}'
    return 'Bs. ' + figure.replace(',', '_').replace('.', ',').replace('_', '.')


def paid_words(task, text):
    """A Venezuelan purchase's note with its payment's figures (order['paid'], order['pagomovil'])."""
    from datetime import datetime
    order = task.order or {}
    paid, store = order.get('paid') or {}, order.get('pagomovil') or {}
    try:
        day = datetime.fromisoformat(str(paid.get('paid_at'))).strftime('%d/%m/%Y')
    except ValueError:
        day = ''
    try:
        from ramps.ve_pagomovil import BANK_NAMES
        bank = BANK_NAMES.get(store.get('bank_code'), store.get('bank_code') or '')
    except Exception:  # noqa: BLE001
        bank = store.get('bank_code') or ''
    payee = ' · '.join(part for part in (bank, store.get('phone'), store.get('cedula')) if part)
    return (say(text, task).replace('{reference}', str(paid.get('reference') or ''))
            .replace('{amount}', _ves(paid.get('paid_ves') or store.get('amount_ves') or ''))
            .replace(' el {date}', f' el {day}' if day else '').replace('{date}', day).replace('{payee}', payee))


def reported_text(task):
    return paid_words(task, REPORTED)


# How a purchase the account was to pay ended, by its stop reason (schema.task_type).
ACCOUNT_STOPPED = {'account_timeout': ACCOUNT_WAIT_EXPIRED}

BREAKDOWN_LABELS = {'products': 'productos', 'shipping': 'envío', 'tax': 'impuestos', 'discount': 'descuento',
                    'fee': 'cargos', 'other': 'otros cargos'}


def breakdown_text(order):
    """' Total $129.00: productos $85.00 + envío $44.00.' in Confío's own words around the store's figures
    (operate.breakdown checked they are on the page and add up), or ''."""
    lines = [line for line in (order or {}).get('breakdown') or [] if line.get('kind') in BREAKDOWN_LABELS]
    if not lines:
        return ''
    parts = [f"{'- ' if line['kind'] == 'discount' else '+ ' if index else ''}{BREAKDOWN_LABELS[line['kind']]} "
             f"{line['amount']}" for index, line in enumerate(lines)]
    return f" Total {order.get('total')}: {' '.join(parts)}."


def paywall_line(task):
    """' Es gratis para ti.' and the like after a 'subscribe' note (smart_account.invitations), or ''."""
    from smart_account.invitations import paywall_line as line
    said = line(getattr(task, 'user', None))
    return f' {said}' if said else ''


def say(text, task):
    """A note's words for this task's store and its country's rail. A booking's Pago Móvil notes say a booking."""
    from . import countries
    if getattr(task, 'kind', 'buy') == 'document':
        text = DOCUMENT_WORDS.get(text, text)
    if getattr(task, 'kind', 'buy') == 'reserve':
        first = (getattr(task, 'order', None) or {}).get('pay_first')
        text = (PAY_FIRST_BOOKING.get(text) if first else None) or BOOKING_WORDS.get(text, text)
    rail = countries.rail(task.country)
    return text.format(site=task.site, pay=rail.name if rail else 'el pago',
                       qr=rail.qr if rail else 'el QR de pago',
                       paste=rail.paste if rail else 'abre el pedido en tu celular y págalo desde Confío',
                       vouches=rail.vouches if rail else '')


def post(task, body, tag, *, intent=None, push=None, push_body=None):
    """A system line that carries the task (or the payment card). Returns the
    message id, or None: a note never breaks a task. `push_body` is what the
    lock screen may show when it must say less than the chat (a balance)."""
    try:
        from assistant.service import post_system_note
        if intent is not None:
            from assistant.engine import PAYMENT_CHIP
            actions = [dict(PAYMENT_CHIP)]
        else:
            actions = [{**TASK_ACTION, 'target': str(task.internal_id)}]
        extra = None
        kept = (getattr(task, 'order', None) or {}).get('document') or {}
        if intent is None and getattr(task, 'kind', 'buy') == 'document' and kept.get('key') \
                and not kept.get('deleted'):
            actions = [{**DOCUMENT_ACTION, 'target': str(task.internal_id)}]
            # Which document the note carries: its name only, never its key (opened through agentDocumentLink).
            extra = {'agent_document': {'task': str(task.internal_id), 'name': str(kept.get('name') or '')[:80]}}
        message, created = post_system_note(
            task.user, body, f'agent_task:{task.internal_id}:{tag}'[:120], actions=actions,
            payment_intent={'id': str(intent.internal_id)} if intent is not None else None, extra=extra)
        if created and push:
            _push(task, push_body if push_body is not None else body, push)
        return message.pk if message is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.error('agent task note was not posted: %s', type(exc).__name__)
        return None


def _push(task, body, kind):
    """A system note sends no push of its own, and these waits last minutes."""
    try:
        from notifications.models import NotificationType
        from notifications.utils import create_notification
        create_notification(
            user=task.user, account=task.account, notification_type=NotificationType.SYSTEM,
            title={'reserve': PUSH_BOOKING, 'document': PUSH_DOCUMENT}.get(getattr(task, 'kind', 'buy'), PUSH)[kind],
            message=body, data={'type': 'agent_task', 'task_id': str(task.internal_id),
                                'screen': 'AssistantThread', **({'fio_event': kind} if kind in ('person', 'check') else {})})
    except Exception as exc:  # noqa: BLE001
        logger.warning('agent task push was not sent: %s', type(exc).__name__)
