from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.http import require_safe
from .fio_pack import catalog, payload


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
