"""Read-only admin on confio_admin_site (config/admin_dashboard.py). A key
is a public address (nothing secret is stored); ops can revoke a key (the
owner then registers a new one in Perfil)."""
from django.contrib import admin, messages
from django.core.paginator import Paginator
from django.utils.functional import cached_property


class _ReadOnly(admin.ModelAdmin):
    # Ordering is the default (-pk) only: a typed ?o=N would sort a year of
    # rows by an unindexed column (sortable_by hides the links, not ?o=).
    FIXED_ORDERING = False

    def changelist_view(self, request, extra_context=None):
        from django.contrib.admin.views.main import ORDER_VAR

        if self.FIXED_ORDERING and ORDER_VAR in request.GET:
            request.GET = request.GET.copy()
            request.GET.pop(ORDER_VAR)
        return super().changelist_view(request, extra_context)

    # URL lookups allowed: exactly the list filters' and the raw-id links'
    # parameters. Anything else (?user_agent__icontains=, ?query__regex=, a
    # hidden column) is refused: no unindexed scan or staff regex over a
    # year of rows, and no reading a hidden column out by counts.
    ALLOWED_LOOKUPS = frozenset()

    def lookup_allowed(self, lookup, value, request=None):
        return lookup in self.ALLOWED_LOOKUPS

    def get_readonly_fields(self, request, obj=None):
        return tuple(f.name for f in self.model._meta.fields if f.name not in (self.exclude or ()))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class AgentApiKeyAdmin(_ReadOnly):
    # A small table (one live key per person, plus each rotation): its two
    # filters (state, revoked_reason) need no index, but its pages follow the
    # same bounded count as the big lists.
    FIXED_ORDERING = True
    show_full_result_count = False
    show_facets = admin.ShowFacets.NEVER
    ALLOWED_LOOKUPS = frozenset({'state', 'revoked_reason', 'revoked_reason__exact', 'user__id__exact'})
    list_display = ('id', 'user', 'address', 'created_at', 'last_used_at', 'last_used_ip', 'revoked_at',
                    'revoked_reason')
    list_filter = ('revoked_reason',)  # with _StateFilter, assigned below its definition
    search_fields = ('address', 'user__id')
    search_help_text = 'Exact key address (0x…) or user id'
    sortable_by = ('id',)
    raw_id_fields = ('user', 'replaces')
    actions = ['revoke_selected']

    def get_search_results(self, request, queryset, search_term):
        from django.db.models import Q

        term = _search_term(search_term)
        if not term:
            return queryset, False
        match = Q(address=term.lower())
        if term.isascii() and term.isdigit() and int(term) <= _MAX_ID:
            match |= Q(user_id=int(term))
        return queryset.filter(match), False

    def has_change_permission(self, request, obj=None):
        # Superusers only, and only so revoke_selected (permissions=['change'])
        # is offered: every field stays read-only.
        # obj None only: the change form stays read-only (a full save of a row
        # loaded before a revoke would bring the dead key back).
        return bool(request.user.is_superuser) and obj is None

    @admin.action(description='Revoke the selected live keys', permissions=['change'])
    def revoke_selected(self, request, queryset):
        from . import keys

        count = 0
        for key in queryset.filter(revoked_at__isnull=True).select_related('user'):
            # This key only: a key rotated in since the page loaded stays.
            # No client info: the event's ip/user_agent describe the owner's
            # device; the staff member is `actor` (and the admin LogEntry).
            revoked = keys.revoke(key.user, None, reason='admin', actor=request.user, key_id=key.pk)
            if revoked is not None:
                self.log_change(request, revoked, 'Revoked from admin')
                count += 1
        self.message_user(request, f'{count} key(s) revoked.', messages.SUCCESS)


class _FixedFilter(admin.SimpleListFilter):
    # OPTIONS, never `choices`: SimpleListFilter.choices(changelist) is the
    # method the admin template calls to render the filter.
    field = ''
    OPTIONS = ()

    def lookups(self, request, model_admin):
        return tuple(self.OPTIONS)

    def queryset(self, request, queryset):
        value = self.value()
        # Only a listed choice filters: a hand-typed ?status=abc is ignored,
        # never a 500.
        if value is None or value not in {code for code, _ in self.lookups(request, None)}:
            return queryset
        return queryset.filter(**{self.field: value})


class _StatusFilter(_FixedFilter):
    title = 'status'
    parameter_name = 'status'
    field = 'status_code'
    OPTIONS = tuple((str(c), str(c)) for c in (200, 400, 401, 403, 404, 405, 429, 500, 503))


class _ErrorFilter(_FixedFilter):
    title = 'error'
    parameter_name = 'error'
    field = 'error_code'

    @property
    def OPTIONS(self):
        from .views import API_MESSAGES
        return tuple((code, code) for code in sorted(API_MESSAGES))


def _search_term(search_term) -> str:
    return (search_term or '').strip()


# Postgres bigint: a longer number is no user id (and would be a 500).
_MAX_ID = 2 ** 63 - 1


class _EstimatedCountPaginator(Paginator):
    """At most COUNT_CAP rows are ever offered (100 pages): the unfiltered
    list of a big table by Postgres's estimate (pg_class.reltuples), a
    filtered or searched list by a capped count. So no page view counts the
    whole table, and no far page walks it either (an OFFSET into a year of
    rows); older rows are reached through the filters and the exact search."""
    EXACT_BELOW = 10_000
    COUNT_CAP = 10_000

    @cached_property
    def count(self):
        from django.db import connection

        query = getattr(self.object_list, 'query', None)
        if query is not None and not query.where and connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute('SELECT reltuples::bigint FROM pg_class WHERE relname = %s',
                               [self.object_list.model._meta.db_table])
                row = cursor.fetchone()
            # -1 = never analysed: no estimate, count (capped) instead.
            if row and row[0] is not None and row[0] >= 0 and row[0] >= self.EXACT_BELOW:
                return min(int(row[0]), self.COUNT_CAP)
        if query is not None:
            return self.object_list[:self.COUNT_CAP].count()
        return super().count


class AgentApiRequestAdmin(_ReadOnly):
    FIXED_ORDERING = True
    # No facet counts, no sorting by unindexed columns: each would read the table.
    show_facets = admin.ShowFacets.NEVER
    sortable_by = ('id',)
    # A year of calls: no full COUNT(*) on every page (neither the total nor
    # the page count of the unfiltered list).
    show_full_result_count = False
    paginator = _EstimatedCountPaginator
    list_select_related = ('user', 'key')
    list_display = ('id', 'created_at', 'user', 'key', 'method', 'path', 'status_code', 'error_code', 'ip',
                    'duration_ms')
    # Fixed choices (no SELECT DISTINCT over the table) and exact searches
    # on indexed columns only.
    list_filter = (_StatusFilter, _ErrorFilter)
    ALLOWED_LOOKUPS = frozenset({'status', 'error', 'user__id__exact', 'key__id__exact'})
    search_fields = ('request_id', 'claimed_address', 'user__id')
    search_help_text = 'Exact request id, key address (0x…) or user id'

    def get_search_results(self, request, queryset, search_term):
        # Exact matches on indexed columns (Django's '=' is iexact: UPPER()
        # defeats the indexes on a year of rows).
        from django.db.models import Q

        term = _search_term(search_term)
        if not term:
            return queryset, False
        # claimed_address is set on every row that named a key (the key's
        # own rows too): no join, so each term uses this table's indexes.
        match = Q(request_id=term) | Q(claimed_address=term.lower())
        if term.isascii() and term.isdigit() and int(term) <= _MAX_ID:
            match |= Q(user_id=int(term))
        return queryset.filter(match), False
    raw_id_fields = ('user', 'key')


class _CodeFilter(_FixedFilter):
    title = 'code'
    parameter_name = 'code'
    field = 'code'

    @property
    def OPTIONS(self):
        from .keys import MESSAGES
        return tuple((code, code) for code in sorted(MESSAGES))


class AgentApiKeyEventAdmin(_ReadOnly):
    FIXED_ORDERING = True
    show_facets = admin.ShowFacets.NEVER
    sortable_by = ('id',)
    show_full_result_count = False
    paginator = _EstimatedCountPaginator
    list_select_related = ('user', 'key', 'actor')
    list_display = ('id', 'created_at', 'user', 'key', 'action', 'operation', 'code', 'actor', 'ip', 'platform',
                    'app_version')
    # 'action' has choices (no DISTINCT); 'code' is free text: fixed choices.
    list_filter = ('action', _CodeFilter)
    ALLOWED_LOOKUPS = frozenset({'action', 'action__exact', 'code', 'user__id__exact', 'key__id__exact',
                                 'actor__id__exact'})
    search_fields = ('key__address', 'user__id')
    search_help_text = 'Exact key address (0x…) or user id'
    raw_id_fields = ('user', 'key', 'actor')

    def get_search_results(self, request, queryset, search_term):
        from django.db.models import Q

        term = _search_term(search_term)
        if not term:
            return queryset, False
        # Key ids first: an OR across a join would read the whole table.
        from .models import AgentApiKey

        match = Q(key_id__in=list(AgentApiKey.objects.filter(address=term.lower()).values_list('pk', flat=True)))
        if term.isascii() and term.isdigit() and int(term) <= _MAX_ID:
            match |= Q(user_id=int(term))
        return queryset.filter(match), False


# Defined above the paginator, so assigned here.
AgentApiKeyAdmin.paginator = _EstimatedCountPaginator


class _StateFilter(_FixedFilter):
    """Live keys (the list ops revoke from) or revoked ones."""
    title = 'state'
    parameter_name = 'state'
    OPTIONS = (('live', 'live'), ('revoked', 'revoked'))

    def queryset(self, request, queryset):
        value = self.value()
        if value == 'live':
            return queryset.filter(revoked_at__isnull=True)
        if value == 'revoked':
            return queryset.filter(revoked_at__isnull=False)
        return queryset


AgentApiKeyAdmin.list_filter = (_StateFilter, 'revoked_reason')



class AgentApiOrderAdmin(_ReadOnly):
    """Which key and which signed request placed each API order; the trade
    itself is on SmartRelayTrade (source 'api')."""
    FIXED_ORDERING = True
    show_facets = admin.ShowFacets.NEVER
    sortable_by = ('id',)
    show_full_result_count = False
    paginator = _EstimatedCountPaginator
    list_select_related = ('user', 'key', 'trade')
    list_display = ('id', 'created_at', 'user', 'key', 'client_order_id', 'request_id', 'trade')
    ALLOWED_LOOKUPS = frozenset({'user__id__exact', 'key__id__exact'})
    search_fields = ('request_id', 'user__id')
    search_help_text = 'Exact request id or user id'
    raw_id_fields = ('user', 'key', 'trade')

    def get_search_results(self, request, queryset, search_term):
        from django.db.models import Q

        term = _search_term(search_term)
        if not term:
            return queryset, False
        match = Q(request_id=term)
        if term.isascii() and term.isdigit() and int(term) <= _MAX_ID:
            match |= Q(user_id=int(term))
        return queryset.filter(match), False
