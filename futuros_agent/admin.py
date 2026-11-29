"""Read-only admin on confio_admin_site (config/admin_dashboard.py)."""
from django.contrib import admin


class _ReadOnly(admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        return tuple(f.name for f in self.model._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class FuturosRoundAdmin(_ReadOnly):
    actions = ['resume_selected']

    def has_change_permission(self, request, obj=None):
        # Superusers only, and only so the action is offered: every field stays read-only.
        return bool(request.user.is_superuser) and obj is None

    @admin.action(description='Resume the selected rounds in attention (after ops funded HYPE or checked them)',
                  permissions=['change'])
    def resume_selected(self, request, queryset):
        from django.utils import timezone
        count = 0
        # Only money on HyperCore that the sweep can move (never a round whose money is in Relay or at home).
        resumable = ('sweep_needs_signature', 'sweep_stuck', 'core_gas_failed', 'core_gas_not_credited')
        for row in queryset.filter(state='attention', error_code__in=resumable):
            facts = {**(row.facts or {}), 'core_gas_attempt': 0, 'sweep_base': row.sweeps, 'empty_seen_at': 0}
            count += type(row).objects.filter(pk=row.pk, state='attention').update(
                state='flat', error_code='', facts=facts, updated_at=timezone.now())
        self.message_user(request, f'{count} round(s) resumed.')

    list_display = ('id', 'created_at', 'user', 'state', 'error_code', 'asset', 'margin_usdt_wei', 'credited_usd6',
                    'returned_usdc6')
    list_filter = ('state',)
    raw_id_fields = ('user', 'account', 'agent_key', 'pull_tx', 'open_tx', 'close_tx', 'home_tx')
    search_fields = ('=user__id', '=client_order_id', '=request_id')


class FuturosAgentAccountAdmin(_ReadOnly):
    list_display = ('id', 'user', 'address', 'owner', 'home', 'deployed', 'created_at')
    raw_id_fields = ('user', 'create_tx')
    search_fields = ('=user__id', '=address')


class FuturosAgentSignatureAdmin(_ReadOnly):
    list_display = ('id', 'user', 'kind', 'key', 'state', 'error_code', 'created_at')
    list_filter = ('kind', 'state')
    raw_id_fields = ('user', 'account', 'tx')


class HyperEvmTxAdmin(_ReadOnly):
    list_display = ('id', 'kind', 'source_id', 'role', 'status', 'signed_tx_hash', 'nonce', 'created_at')
    list_filter = ('status', 'kind', 'role')
    search_fields = ('=signed_tx_hash', '=source_id')
