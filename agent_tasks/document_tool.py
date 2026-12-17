"""The assistant's tool for a government document (documents.py). The goal is the person's own words; the model
names only the official site, and code accepts nothing but a government host (sites.government)."""
import logging

from . import conf, service, sites
from .assistant_tool import goal_of

logger = logging.getLogger(__name__)

NAME = 'get_government_document'


def ready(viewer):
    try:
        return bool(conf.get('AGENT_TASKS_ENABLED') and conf.get('AGENT_TASKS_DOCUMENTS_ENABLED')
                    and viewer.user is not None and viewer.account_type == 'personal' and not viewer.is_employee
                    and service.documents_supported(viewer.request_meta) and conf.browserbase_api_key()
                    and service.worker_alive())
    except Exception:  # noqa: BLE001 - no tool is always safe
        logger.warning('agent document tool check failed', exc_info=True)
        return False


def spec():
    return {
        'type': 'function', 'name': NAME, 'strict': True,
        'description': (
            'Saca por la persona un documento suyo de un sitio oficial del gobierno de su país, con un navegador en '
            'la nube, y se lo deja aquí como PDF: un certificado de antecedentes, su constancia de RUT, RIF, NIT o '
            'CURP, una partida o acta, un certificado de afiliación o de situación tributaria. Úsalo solo cuando '
            'ella lo pide en su mensaje. `site` es el sitio oficial que lo emite (dominio .gob, .gov, .gub o .go '
            'de su país, o la página exacta del trámite si la conoces: "antecedentes.policia.gov.co:7005", '
            '"www.gob.mx/curp", "sii.cl", "registrocivil.cl"); si no estás seguro de cuál es, pregúntale. '
            '`what` es qué documento, con sus palabras. Solo documentos de ella, nunca de otra persona. El agente '
            'escribe sus datos verificados en el formulario solo después de que ella lo aprueba aquí; un CAPTCHA o '
            'un inicio de sesión los hace ella en la pantalla, y su contraseña nunca se guarda. Nunca paga tasas '
            'ni envía trámites: si el documento cuesta o pide un trámite, se lo dice. Di que lo estás buscando, '
            'nunca que ya lo tienes.'),
        'parameters': {'type': 'object',
                       'properties': {'what': {'type': 'string'}, 'site': {'type': 'string'}},
                       'required': ['what', 'site'], 'additionalProperties': False},
    }


def call(viewer, texts, *, saw_web, site, recent=None):
    """(tool result for the model, task or None). `texts`: her typed messages, newest first."""
    if saw_web:
        return {'ok': False, '_denied': True,
                'motivo': 'No empiezo trámites en un mensaje en que busqué en internet. Pídemelo aparte.'}, None
    if not texts or len(texts[0]) > service.MAX_GOAL_CHARS:
        return {'ok': False, '_denied': True, 'motivo': 'Pídele que diga en una frase qué documento necesita.'}, None
    if sites.government(site) is None:
        return {'ok': False, '_denied': True,
                'motivo': ('Ese no es un sitio oficial del gobierno. Usa el dominio oficial (.gob, .gov) que '
                           'emite ese documento, o pregúntale cuál es.')}, None
    goal = goal_of(texts, recent)
    try:
        task = service.start(viewer.account, viewer.user, goal=goal, site=site, meta=viewer.request_meta,
                             kind='document')
    except service.TaskRefused as exc:
        return {'ok': False, 'motivo': str(exc)}, None
    except Exception:  # noqa: BLE001 - an honest no
        logger.exception('agent document task was not started')
        return {'ok': False, 'motivo': 'No pude empezar a buscar el documento ahora.'}, None
    return {'ok': True, 'sitio': task.site, 'estado': 'empezando',
            'instruccion': ('Todavía no lo tiene y puede no lograrlo. Di en una frase que lo estás buscando en ese '
                            'sitio, que antes de escribir sus datos se lo pedirás aquí y que, si el sitio pide '
                            'comprobar que es una persona o iniciar sesión, lo hará ella en la pantalla. No la mandes '
                            'al sitio.')}, task
