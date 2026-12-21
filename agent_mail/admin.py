"""Counts and states only: no mail, subject or sender is ever shown here."""
from django.contrib import admin


class MailboxAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'status', 'pause_reason', 'used_bytes', 'shown_at', 'created_at')
    list_filter = ('status', 'pause_reason')
    search_fields = ('user__username', 'local_part')
    readonly_fields = ('user', 'local_part', 'used_bytes', 'shown_at', 'created_at', 'retired_at', 'purged_at')
    fields = ('user', 'local_part', 'status', 'pause_reason', 'used_bytes', 'shown_at', 'created_at', 'retired_at',
              'purged_at')

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        # Paused or active by hand; retired only by closing the account (ingest.retire deletes its mail).
        if db_field.name == 'status':
            kwargs['choices'] = [(value, label) for value, label in db_field.choices if value != 'retired']
        return super().formfield_for_choice_field(db_field, request, **kwargs)

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, 'status', 'pause_reason') if obj is not None and obj.status == 'retired' else fields

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False   # retiring is the sweep's: an address is never freed for someone else
