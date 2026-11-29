"""api.confio.lat: the host for outside APIs only (the agent API under /agent/v1/, the billing API under /v1/).

A request whose Host is settings.API_HOST is routed with config.urls_api, which has nothing else: the app's
GraphQL, the admin, the portal and the website are never reachable there. Any other path gets a JSON 404 right
here, before WhiteNoise (which would otherwise serve the website's files on any host). confio.lat keeps its own
URLconf, where the old /api/agent path answers 410 with the new base URL. First in MIDDLEWARE.

API_HOST is empty off mainnet (testnet, local): the agent API is then on the app's own host at /agent/v1/."""
import re

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

# The agent API's segment (config/urls_api.py: any case, the segment ends there) or billing's /v1/.
API_PATHS = re.compile(r'^/+(?:[aA][gG][eE][nN][tT](?![^/\s\x00-\x1f\x7f])|v1/)')
# The agent API's paths on the app host, new or old (/agent, /api/agent): with an API_HOST, a 410 that names it.
APP_HOST_AGENT_PATHS = re.compile(r'^/*(?:[aA][pP][iI]/+)?[aA][gG][eE][nN][tT](?![^/\s\x00-\x1f\x7f])')


def _host(request) -> str:
    host = str((getattr(request, 'META', {}) or {}).get('HTTP_HOST', '') or '').strip().lower()
    host = host.rsplit(':', 1)[0] if host.count(':') == 1 else host  # a port, never an IPv6 literal
    return host.removesuffix('.')  # the FQDN form, as Django's own host check accepts it


def is_api_host(request) -> bool:
    api = str(getattr(settings, 'API_HOST', '') or '').strip().lower()
    return bool(api) and _host(request) == api


def agent_base_url(request) -> str:
    """Always https (a bot copying it must never send its orders in clear)."""
    host = getattr(settings, 'API_HOST', '')
    if not host:  # off mainnet: the host the app asked (a context without one: the request's raw Host)
        try:
            host = request.get_host()
        except Exception:
            host = _host(request) or 'localhost'
    return f'https://{host}/agent/v1/'


def _not_found():
    return JsonResponse({'error': {'code': 'not_found', 'message': 'No encontrado.'}}, status=404)


@csrf_exempt
def agent_api_moved(request, *args, **kwargs):
    """The app host's old /api/agent/…: says where the agent API is now (never the website's page)."""
    base = agent_base_url(request)
    return JsonResponse({'error': {'code': 'moved', 'message': f'La API de agentes ahora está en {base}',
                                   'base_url': base}}, status=410)


class ApiHostMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if is_api_host(request):
            if not API_PATHS.match(request.path_info or ''):
                return _not_found()
            request.urlconf = 'config.urls_api'
        elif getattr(settings, 'API_HOST', '') and APP_HOST_AGENT_PATHS.match(request.path_info or ''):
            return agent_api_moved(request)  # read per request (urls.py is built once, at import)
        return self.get_response(request)
