from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.http import require_safe
from .fio_pack import BASE, catalog, payload
from functools import lru_cache
from io import BytesIO
from notifications.fio_push import FACES


@require_safe
def manifest(request):
    pack = catalog()
    tag = '"' + pack['version'] + '"'
    response = (HttpResponse(status=304) if request.headers.get('If-None-Match') == tag
                else JsonResponse(pack))
    response['Cache-Control'] = 'public, max-age=60, s-maxage=60, must-revalidate'
    response['ETag'] = tag
    return response


@require_safe
def sprite(request, digest):
    data = payload(digest)
    if data is None:
        raise Http404
    response = HttpResponse(data, content_type='image/png')
    response['Cache-Control'] = 'public, max-age=31536000, immutable, no-transform'
    response['X-Content-Type-Options'] = 'nosniff'
    response['ETag'] = '"' + digest + '"'
    return response


@lru_cache(maxsize=len(FACES))
def _push_png(face):
    from PIL import Image
    output = BytesIO()
    with Image.open(BASE / f'{face}.png') as sheet:
        sheet.crop((0, 0, sheet.height, sheet.height)).save(output, 'PNG')
    return output.getvalue()


@require_safe
def push_face(request, face):
    if face not in FACES:
        raise Http404
    response = HttpResponse(_push_png(face), content_type='image/png')
    response['Cache-Control'] = 'public, max-age=3600'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
