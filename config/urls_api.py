"""The URLconf of settings.API_HOST (api.confio.lat; config/api_host.py): outside APIs only."""
from django.urls import include, path, re_path

from agent_api import views as agent_views

urlpatterns = [
    # The agent API (agent_api/urls.py), case-insensitive by character classes (Django's reverse() refuses inline
    # flags project-wide); the lookahead ends the segment, so /agentx never matches.
    re_path(r'^/*[aA][gG][eE][nN][tT](?![^/\s\x00-\x1f\x7f])', include('agent_api.urls')),
    path('v1/', include('billing.api.urls')),
    # A miss under /agent (ApiHostMiddleware already 404s every other path, unrecorded): the agent API's JSON 404.
    re_path(r'^[\s\S]*$', agent_views.NotFoundView.as_view(), name='api_host_not_found'),
]
