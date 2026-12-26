"""config URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/3.0/topics/http/urls/
"""
from django.contrib import admin
from django.http import HttpResponseBadRequest, HttpResponseNotFound
from django.urls import path, include, re_path
from django.views.decorators.csrf import csrf_exempt
from assistant import fio_views
from django.contrib.admin.views.decorators import staff_member_required
from graphene_django.views import GraphQLView
from agent_tasks.views import document as agent_document_view
from agent_mail.views import attachment as agent_mail_file_view
from .views import (
    terms_view,
    privacy_view,
    deletion_view,
    entity_page,
    robots_txt,
    llms_txt,
    public_sitemap,
    portal_login_complete,
    portal_login_redirect,
    portal_logout,
    portal_setup_2fa_redirect,
)
from django.views.generic import TemplateView
from django.views.generic.base import RedirectView
from django.conf import settings
from django.conf.urls.static import static
from two_factor.urls import urlpatterns as tf_urls
import json
import re
import logging

# Customize admin site
admin.site.site_header = "Confío Admin"
admin.site.site_title = "Confío Admin Portal"
admin.site.index_title = "Welcome to Confío Administration"

logger = logging.getLogger(__name__)


def _should_log_graphql_request_details():
    return settings.DEBUG

class LoggingGraphQLView(GraphQLView):
    def get_context(self, request):
        """Override to add account context to GraphQL context"""
        context = super().get_context(request)

        # Derive account context from JWT, not from legacy request attributes
        try:
            from users.jwt_context import get_jwt_business_context_with_validation

            class FakeInfo:
                def __init__(self, ctx):
                    self.context = ctx

            jwt_ctx = get_jwt_business_context_with_validation(FakeInfo(context), required_permission=None)
            if jwt_ctx:
                context.active_account_type = jwt_ctx.get('account_type', 'personal')
                context.active_account_index = jwt_ctx.get('account_index', 0)
                context.active_business_id = jwt_ctx.get('business_id')
                # Mirror onto request for downstream logging that still reads request.*
                setattr(request, 'active_account_type', context.active_account_type)
                setattr(request, 'active_account_index', context.active_account_index)
                setattr(request, 'active_business_id', context.active_business_id)
            else:
                # Default to personal if no JWT context
                context.active_account_type = 'personal'
                context.active_account_index = 0
                context.active_business_id = None
        except Exception:
            # On any failure, keep safe defaults
            context.active_account_type = 'personal'
            context.active_account_index = 0
            context.active_business_id = None

        if _should_log_graphql_request_details():
            logger.info(
                "GraphQL Context - User: %s, Account Type: %s, Account Index: %s",
                getattr(context.user, 'id', None),
                context.active_account_type,
                context.active_account_index,
            )

        return context
    
    def dispatch(self, request, *args, **kwargs):
        # Graphene accepts the operation in the URL as well as the body.
        # Nothing we ship does that, and a URL carries the operation and its
        # arguments into places no resolver can reach: nginx's access log,
        # its error log when the upstream is down, the Referer of whatever
        # the browser loads next. Refuse it here too, so the rule holds even
        # where the edge config has not been deployed yet. GraphiQL needs it
        # in development, and DEBUG is never on in production.
        if not settings.DEBUG and ('query' in request.GET or 'variables' in request.GET):
            return HttpResponseBadRequest('Send the GraphQL operation in the request body.')
        if request.method == 'POST':
            try:
                body = json.loads(request.body)
                query = body.get('query', '')
                # Graphene also accepts the operation in the URL query string,
                # so a body carrying only `variables` would otherwise look
                # harmless here and get logged verbatim. Judge both.
                routed_query = f"{query}\n{request.GET.get('query', '') or ''}"
                membership_claim = any(field in routed_query for field in (
                    'claimInstitutionMembership', 'applyCobreBreb', 'brebLocationChallenge', 'verifyBrebLocation'))
                # Wallet recovery diagnostics are sanitized in the resolver,
                # but this log runs BEFORE that, on the raw body.
                sensitive = membership_claim or any(field in routed_query for field in (
                    'reportWalletRecoveryDiagnostic', 'analyzeAssistantCalendar',
                    'AssistantMail', 'assistantMail',
                    # Sign-in, session and push tokens.
                    'refreshToken', 'firebaseIdToken', 'registerFcmToken', 'verificationCode',
                    # A store's sign-in and one-time code (agent_tasks): never in a log.
                    'signInAgentStore', 'giveAgentCode',
                    # The person's WhatsApp: phone, pairing code, chats, messages (whatsapp_link).
                    'WhatsApp', 'whatsApp',
                    # A recipient's phone number, or the person's contact numbers.
                    'resolveRecipientForPhone', 'prepareLinkInvite', 'saveRecipient', 'forgetRecipient',
                    'prepareBscSend', 'prepareBscInvite', 'sendTransactionsWithFriend',
                    'unifiedTransactionsWithFriend', 'checkUsersByPhones', 'inviteContactsToTeam',
                    'preparePaymentIntent', 'createVePagomovilSend', 'createVePagomovilTopUp',
                    'saveVePagomovilAgendaEntry', 'saveSmartAccountPagoMovilDestination'))
                # No values: any of them can be a token, a code or personal data.
                # Variables by name, and quoted text inside the query blanked
                # (closed or not: this runs before GraphQL validates it).
                shown_query = re.sub(r'"""[\s\S]*?(?:"""|$)|"(?:\\.|[^"\\\n])*(?:"|$|\n)', '"..."',
                                     str(query)) if settings.DEBUG else ''
                variables = body.get('variables')
                variable_names = sorted(variables) if isinstance(variables, dict) else []
                if _should_log_graphql_request_details():
                    logger.info("GraphQL Query: %s", '[redacted]' if sensitive else shown_query)
                    logger.info("GraphQL Variables: %s", '[redacted]' if sensitive else variable_names)

                # Derive and align request account context from JWT prior to logging
                try:
                    from users.jwt_context import get_jwt_business_context_with_validation

                    class FakeInfo:
                        def __init__(self, ctx):
                            self.context = ctx

                    jwt_ctx = get_jwt_business_context_with_validation(FakeInfo(request), required_permission=None)
                    if jwt_ctx:
                        setattr(request, 'active_account_type', jwt_ctx.get('account_type', 'personal'))
                        setattr(request, 'active_account_index', jwt_ctx.get('account_index', 0))
                        setattr(request, 'active_business_id', jwt_ctx.get('business_id'))
                except Exception:
                    # Keep existing attributes if derivation fails
                    pass

                # Log aligned account context
                if _should_log_graphql_request_details():
                    logger.info(
                        "Request Account Context - Type: %s, Index: %s",
                        getattr(request, 'active_account_type', 'not set'),
                        getattr(request, 'active_account_index', 'not set'),
                    )
                
                # Log balance queries specifically
                if settings.DEBUG and 'accountBalance' in query:
                    logger.info(
                        "BALANCE QUERY DETECTED - User: %s, Authenticated: %s",
                        getattr(request.user, 'id', None),
                        request.user.is_authenticated,
                    )
                
                # Log conversion mutations specifically (informational)
                if settings.DEBUG and (
                    'convertUsdcToCusd' in query or 'convertCusdToUsdc' in query
                ):
                    logger.info(
                        "CONVERSION MUTATION DETECTED - Query: %s, Variables: %s",
                        '[redacted]' if sensitive else shown_query[:200],
                        '[redacted]' if sensitive else variable_names,
                    )
            except Exception as e:
                logger.error("Error parsing GraphQL request: %s", str(e))
        return super().dispatch(request, *args, **kwargs)

from .admin_dashboard import confio_admin_site
from config.sitemaps import StaticPageSitemap
from inbox.feeds import DiscoverFeed
from inbox.views import discover_feed, discover_post_detail
from inbox.sitemaps import DiscoverSitemap

sitemaps = {
    'static': StaticPageSitemap,
    'discover': DiscoverSitemap,
}

def retired_admin_route(request):
    """Do not redirect retired admin URLs or reveal the current route."""
    return HttpResponseNotFound()


urlpatterns = [
    re_path(r'^(?:confio-control-panel|admin)(?:/.*)?$', retired_admin_route),
    # Ensure /admin (no trailing slash) redirects to /admin/
    # path('admin', RedirectView.as_view(url='/admin/', permanent=True)), # Disabled for security obfuscation
    path('', include(tf_urls)),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('llms.txt', llms_txt, name='llms_txt'),
    path('sitemap.xml', public_sitemap, {'sitemaps': sitemaps}, name='django.contrib.sitemaps.views.sitemap'),
    path(f'{settings.ADMIN_PATH}/', confio_admin_site.urls),
    # Her government document's PDF (agent_tasks/views.py): under /graphql/, the one path the app's host proxies.
    path('graphql/agent-document/<str:token>/', agent_document_view, name='agent-document'),
    # A file in her Confío IA mailbox (agent_mail/views.py), by a two-minute signed link.
    path('graphql/agent-mail-file/<str:token>/', agent_mail_file_view, name='agent-mail-file'),
    path('graphql/fio/v1/manifest.json', fio_views.manifest),
    path('graphql/fio/v1/push/<slug:face>.png', fio_views.push_face),
    re_path(r'^graphql/fio/v1/(?P<digest>[a-f0-9]{64})\.png$', fio_views.sprite),
    path('graphql/', csrf_exempt(LoggingGraphQLView.as_view(graphiql=True))),
    path('v1/', include('billing.api.urls')),
    path('portal/login/', portal_login_redirect, name='portal_login'),
    path('portal/login-complete/', portal_login_complete, name='portal_login_complete'),
    path('portal/logout/', portal_logout, name='portal_logout'),
    path('portal/setup-2fa/', portal_setup_2fa_redirect, name='portal_setup_2fa'),
    path('discover/feed.xml', DiscoverFeed(), name='discover_feed_xml'),
    re_path(r'^discover/?$', discover_feed, name='discover_feed'),
    re_path(r'^discover/(?P<post_id>\d+)/(?P<slug>[-\w]+)/?$', discover_post_detail, name='discover_post_detail'),
    re_path(r'^discover/(?P<post_id>\d+)/?$', discover_post_detail, name='discover_post_detail_no_slug'),
    re_path(r'^about/(?P<entity_slug>julian-moon|confio-news)/?$', entity_page, name='entity_page'),
    path('faq/', RedirectView.as_view(url='/about/confio-news', permanent=True)),
    path('faq', RedirectView.as_view(url='/about/confio-news', permanent=True)),
    re_path(r'^terms/?$', terms_view, name='terms'),
    re_path(r'^privacy/?$', privacy_view, name='privacy'),
    re_path(r'^deletion/?$', deletion_view, name='deletion'),
    # Old links to the hand-written static copies. Never add those files back to web/public:
    # WhiteNoise would serve them ahead of this redirect.
    re_path(r'^(?P<page>privacy|deletion|terms)\.html/?$',
            RedirectView.as_view(url='/%(page)s', permanent=True), name='legal_html_redirect'),
]

# Add media files before catch-all pattern in DEBUG mode
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

# Import the index view
from .views import index
from .views import guardarian_transaction_proxy, guardarian_fiat_currencies
from ramps.views import koywe_webhook, pagoasap_webhook, vexpay_webhook
from payment_accounts.views import cobre_webhook, infinia_webhook
from security.views import didit_webhook
from whatsapp_link.views import bridge_events as whatsapp_bridge_events
from assistant.gmail.views import gmail_connect_callback
from security.app_version import app_version
from users.funnel_ingest import funnel_ingest
from content_ingestion.views import enqueue_ai_context_commit, enqueue_telegram_sync
from .api_host import agent_api_moved

# Catch-all pattern should be last
urlpatterns += [
    path('api/app-version/', app_version, name='app_version'),
    # The agent API is on settings.API_HOST (api.confio.lat/agent/v1/: config/urls_api.py); its old path here
    # says so (410, JSON). Off mainnet (no API_HOST) it is on this host at /agent/v1/.
    re_path(r'^/*[aA][pP][iI]/+[aA][gG][eE][nN][tT](?![^/\s\x00-\x1f\x7f])', agent_api_moved),
    *([] if getattr(settings, 'API_HOST', '') else [
        re_path(r'^/*[aA][gG][eE][nN][tT](?![^/\s\x00-\x1f\x7f])', include('agent_api.urls'))]),
    path('api/didit/webhook/', didit_webhook, name='didit_webhook'),
    path('api/koywe/webhook/', koywe_webhook, name='koywe_webhook'),
    path('api/vexpay/webhook/', vexpay_webhook, name='vexpay_webhook'),
    path('api/pagoasap/webhook/', pagoasap_webhook, name='pagoasap_webhook'),
    path('api/payment-accounts/cobre/webhook/', cobre_webhook, name='cobre_payment_webhook'),
    path('api/payment-accounts/infinia/webhook/', infinia_webhook, name='infinia_payment_webhook'),
    # whatsapp-bridge on this host delivers WhatsApp events here (whatsapp_link/views.py: token + no proxy).
    path('internal/whatsapp-bridge/events', whatsapp_bridge_events, name='whatsapp_bridge_events'),
    path('gmail/connect/callback/', gmail_connect_callback, name='gmail_connect_callback'),
    path('api/funnel/ingest/', funnel_ingest, name='funnel_ingest'),
    path('api/content-ingestion/telegram-sync/', enqueue_telegram_sync, name='content_ingestion_telegram_sync'),
    path('api/content-ingestion/ai-context/', enqueue_ai_context_commit, name='content_ingestion_ai_context'),
    path('api/guardarian/fiat/', guardarian_fiat_currencies, name='guardarian_fiat_currencies'),
    path('api/guardarian/transaction/', guardarian_transaction_proxy, name='guardarian_transaction_proxy'),
    re_path(r'^.*$', index),
]
