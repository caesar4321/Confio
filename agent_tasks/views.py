"""Her government document (documents.py), opened from its card in the chat.

The link is a short signed token naming her task (agentDocumentLink): only it opens the file, for a few minutes,
and only while the document is kept. It is served under /graphql/ because that is the path the app's own host
sends to Django."""
import logging

from django.http import HttpResponse, HttpResponseNotFound
from django.views.decorators.http import require_GET

from . import documents

logger = logging.getLogger(__name__)


@require_GET
def document(request, token):
    task = documents.task_of_token(token)
    if task is None:
        return HttpResponseNotFound('Este enlace ya venció. Vuelve a tocar el documento en Confío.')
    try:
        found = documents.read(task)
    except Exception as exc:  # noqa: BLE001 - by type: the file could not be read
        logger.warning('agent document %s not read: %s', task.internal_id, type(exc).__name__)
        found = None
    if found is None:
        return HttpResponseNotFound('Ese documento ya no está guardado.')
    data, name = found
    response = HttpResponse(data, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{documents.file_name(name)}"'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Referrer-Policy'] = 'no-referrer'
    return response
