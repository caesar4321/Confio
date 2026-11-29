from django.urls import re_path

from . import views

# Case-insensitive by character classes, never inline (?i)/(?s) flags:
# Django's reverse() refuses those for the whole project.
urlpatterns = [
    re_path(r'^/+[vV]1/*$', views.DocsView.as_view(), name='agent_api_docs'),
    re_path(r'^/+[vV]1/+[aA][cC][cC][oO][uU][nN][tT]/*$', views.AccountView.as_view(), name='agent_api_account'),
    re_path(r'^/+[vV]1/+[mM][aA][rR][kK][eE][tT][sS]/*$', views.MarketsView.as_view(), name='agent_api_markets'),
    re_path(r'^/+[vV]1/+[pP][rR][iI][cC][eE][sS]/*$', views.PricesView.as_view(), name='agent_api_prices'),
    re_path(r'^/+[vV]1/+[pP][oO][sS][iI][tT][iI][oO][nN][sS]/*$', views.PositionsView.as_view(), name='agent_api_positions'),
    re_path(r'^/+[vV]1/+[hH][iI][sS][tT][oO][rR][yY]/*$', views.HistoryView.as_view(), name='agent_api_history'),
    re_path(r'^/+[vV]1/+[oO][rR][dD][eE][rR][sS]/*$', views.OrdersView.as_view(), name='agent_api_orders'),
    re_path(r'^/+[vV]1/+[oO][rR][dD][eE][rR][sS]/+(?P<order_id>[0-9a-fA-F-]{32,36})/*$', views.OrderView.as_view(),
            name='agent_api_order'),
    re_path(r'^/+[vV]1/+[fF][uU][tT][uU][rR][oO][sS]/+[oO][rR][dD][eE][rR][sS]/*$', views.FuturosOrdersView.as_view(),
            name='agent_api_futuros_orders'),
    re_path(r'^/+[vV]1/+[fF][uU][tT][uU][rR][oO][sS]/+[oO][rR][dD][eE][rR][sS]/+(?P<order_id>[0-9a-fA-F-]{32,36})/*$',
            views.FuturosOrderView.as_view(), name='agent_api_futuros_order'),
    # Last: nothing under /agent on api.confio.lat (with or without the slash) falls through to the website.
    re_path(r'^[\s\S]*$', views.NotFoundView.as_view(), name='agent_api_not_found'),
]
