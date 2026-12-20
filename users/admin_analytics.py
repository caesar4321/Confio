"""
Django Admin integration for analytics metrics

Provides admin interfaces for viewing and managing DAU/WAU/MAU snapshots.
"""

import logging

from django import forms
from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.utils import timezone
from django.db.models import Count, F, IntegerField, OuterRef, Subquery
from django.db.models.functions import Coalesce
from datetime import timedelta
from decimal import Decimal

from .models_analytics import DailyMetrics, CountryMetrics, FunnelEvent, FunnelDailyRollup, UserActivityDay
from .models import User
from .analytics import count_all_signups_for_date, count_cohort_onboarded_for_date

logger = logging.getLogger(__name__)


@admin.register(DailyMetrics)
class DailyMetricsAdmin(admin.ModelAdmin):
    """Admin interface for daily metrics snapshots"""
    
    list_display = (
        'date',
        'raw_signups_display',
        'phone_signups_display',
        'phone_completion_rate_display',
        'dau_display',
        'wau_display',
        'mau_display',
        'total_users_display',
        'engagement_ratio',
        'growth_indicator',
        'created_at',
    )
    list_filter = ('date', 'created_at')
    search_fields = ('date',)
    date_hierarchy = 'date'
    ordering = ('-date',)
    
    # All fields are read-only (snapshots shouldn't be manually edited)
    readonly_fields = (
        'date', 'dau', 'wau', 'mau', 'total_users', 'new_users_today',
        'dau_mau_ratio', 'created_at', 'growth_details'
    )
    
    fieldsets = (
        ('Snapshot Date', {
            'fields': ('date', 'created_at')
        }),
        ('Activity Metrics', {
            'fields': ('dau', 'wau', 'mau', 'dau_mau_ratio')
        }),
        ('User Growth', {
            'fields': ('total_users', 'new_users_today')
        }),
        ('Growth Analysis', {
            'fields': ('growth_details',),
            'classes': ('collapse',)
        }),
    )
    
    def has_add_permission(self, request):
        """Prevent manual creation - use management command or Celery task"""
        return False
    
    def has_delete_permission(self, request, obj=None):
        """Allow deletion for cleanup"""
        return request.user.is_superuser
    
    def dau_display(self, obj):
        """Display DAU with formatting"""
        return format_html(
            '<strong style="font-size: 1.1em; color: #3B82F6;">{}</strong>',
            f"{obj.dau:,}"
        )
    dau_display.short_description = 'DAU'
    dau_display.admin_order_field = 'dau'

    def raw_signups_display(self, obj):
        """Display all raw signups, including incomplete onboarding."""
        if not hasattr(obj, '_raw_signups'):
            obj._raw_signups = count_all_signups_for_date(obj.date)
        return f"{obj._raw_signups:,}"
    raw_signups_display.short_description = 'All Signups'

    def phone_signups_display(self, obj):
        """Display signups that completed phone capture."""
        return format_html(
            '<strong style="color: #10B981;">{}</strong>',
            f"{obj.new_users_today:,}"
        )
    phone_signups_display.short_description = 'New users (finished signup)'
    phone_signups_display.admin_order_field = 'new_users_today'

    def phone_completion_rate_display(self, obj):
        """Display the share of the day's new accounts that finished signup."""
        raw_signups = getattr(obj, '_raw_signups', None)
        if raw_signups is None:
            raw_signups = count_all_signups_for_date(obj.date)
            obj._raw_signups = raw_signups

        if raw_signups == 0:
            return format_html('<span style="color: gray;">N/A</span>')

        # One cohort: of the accounts created that day, how many finished
        # signup. new_users_today counts finishes dated that day (an old
        # account finishing then included), a different base.
        ratio = count_cohort_onboarded_for_date(obj.date) / raw_signups
        color = '#10B981' if ratio >= 0.80 else '#F59E0B' if ratio >= 0.60 else '#EF4444'
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            f"{ratio:.1%}"
        )
    phone_completion_rate_display.short_description = 'Signup → Onboarded'
    
    def wau_display(self, obj):
        """Display WAU with formatting"""
        return format_html(
            '<strong style="font-size: 1.1em; color: #8B5CF6;">{}</strong>',
            f"{obj.wau:,}"
        )
    wau_display.short_description = 'WAU'
    wau_display.admin_order_field = 'wau'
    
    def mau_display(self, obj):
        """Display MAU with formatting"""
        return format_html(
            '<strong style="font-size: 1.1em; color: #10B981;">{}</strong>',
            f"{obj.mau:,}"
        )
    mau_display.short_description = 'MAU'
    mau_display.admin_order_field = 'mau'
    
    def total_users_display(self, obj):
        """Display the phone-complete user base."""
        return f"{obj.total_users:,}"
    total_users_display.short_description = 'Phone Users'
    total_users_display.admin_order_field = 'total_users'
    
    def engagement_ratio(self, obj):
        """Display DAU/MAU ratio as engagement indicator"""
        ratio = obj.dau_mau_ratio
        
        # Color code based on engagement level
        if ratio >= Decimal('0.20'):
            color = '#10B981'  # Green - excellent
        elif ratio >= Decimal('0.10'):
            color = '#F59E0B'  # Orange - good
        else:
            color = '#EF4444'  # Red - needs improvement
        
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            f"{ratio:.1%}"
        )
    engagement_ratio.short_description = 'DAU/MAU'
    engagement_ratio.admin_order_field = 'dau_mau_ratio'
    
    def growth_indicator(self, obj):
        """Display week-over-week growth indicator"""
        growth = obj.get_growth_rate(days_back=7)
        
        if growth is None:
            return format_html('<span style="color: gray;">N/A</span>')
        
        # Color code based on growth
        if growth > 0:
            color = '#10B981'  # Green
            icon = '📈'
        elif growth < 0:
            color = '#EF4444'  # Red
            icon = '📉'
        else:
            color = '#6B7280'  # Gray
            icon = '➡️'
        
        return format_html(
            '<span style="color: {};">{} {}%</span>',
            color,
            icon,
            f"{growth:+.1f}"
        )
    growth_indicator.short_description = 'WoW Growth'
    
    def growth_details(self, obj):
        """Display detailed growth analysis"""
        growth_7d = obj.get_growth_rate(days_back=7)
        growth_30d = obj.get_growth_rate(days_back=30)
        
        html = '<table style="width: 100%; font-size: 14px;">'
        html += '<tr><th style="text-align: left;">Period</th><th style="text-align: right;">MAU Growth</th></tr>'
        
        if growth_7d is not None:
            color = '#10B981' if growth_7d > 0 else '#EF4444'
            html += f'<tr><td>Week-over-Week</td><td style="text-align: right; color: {color}; font-weight: bold;">{growth_7d:+.2f}%</td></tr>'
        
        if growth_30d is not None:
            color = '#10B981' if growth_30d > 0 else '#EF4444'
            html += f'<tr><td>Month-over-Month</td><td style="text-align: right; color: {color}; font-weight: bold;">{growth_30d:+.2f}%</td></tr>'
        
        html += '</table>'
        
        return format_html(html)
    growth_details.short_description = 'Growth Analysis'
    
    actions = ['capture_snapshot_now']

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['title'] = 'Daily Metrics (Phone-Complete User Base)'
        return super().changelist_view(request, extra_context=extra_context)
    
    def capture_snapshot_now(self, request, queryset):
        """Manual action to capture a snapshot for today"""
        from users.analytics import snapshot_daily_metrics
        from datetime import date
        
        try:
            target_date = (timezone.now() - timedelta(days=1)).date()
            snapshot = snapshot_daily_metrics(target_date)
            
            self.message_user(
                request,
                f"Successfully captured metrics for {target_date}: DAU={snapshot.dau:,}, MAU={snapshot.mau:,}",
                level='success'
            )
        except Exception as e:
            self.message_user(
                request,
                f"Error capturing metrics: {str(e)}",
                level='error'
            )
    
    capture_snapshot_now.short_description = "Capture snapshot for yesterday"


@admin.register(CountryMetrics)
class CountryMetricsAdmin(admin.ModelAdmin):
    """Admin interface for country-specific metrics"""
    
    list_display = (
        'country_display',
        'date',
        'mau_display',
        'wau_display',
        'dau_display',
        'active_fcm_users_display',
        'total_users_display',
        'new_users_display',
        'mau_penetration_display',
        'active_fcm_penetration_display',
    )
    list_filter = ('country_code', 'date', 'created_at')
    search_fields = ('country_code', 'date')
    date_hierarchy = 'date'
    ordering = ('-date', '-mau')
    
    # All fields are read-only
    readonly_fields = (
        'date', 'country_code', 'dau', 'wau', 'mau',
        'total_users', 'new_users_today', 'created_at'
    )
    
    fieldsets = (
        ('Location & Date', {
            'fields': ('country_code', 'date', 'created_at')
        }),
        ('Activity Metrics', {
            'fields': ('dau', 'wau', 'mau')
        }),
        ('User Base', {
            'fields': ('total_users', 'new_users_today')
        }),
    )
    
    def has_add_permission(self, request):
        """Prevent manual creation"""
        return False
    
    def has_delete_permission(self, request, obj=None):
        """Allow deletion for cleanup"""
        return request.user.is_superuser

    def get_queryset(self, request):
        """Annotate each country row with current distinct users who have an active FCM token."""
        queryset = super().get_queryset(request)
        active_fcm_users = (
            User.objects.filter(
                country=OuterRef('country_code'),
                is_active=True,
                fcm_tokens__is_active=True,
            )
            .values('country')
            .annotate(count=Count('id', distinct=True))
            .values('count')[:1]
        )
        return queryset.annotate(
            active_fcm_users=Coalesce(
                Subquery(active_fcm_users, output_field=IntegerField()),
                0,
            )
        )
    
    def country_display(self, obj):
        """Display country with flag"""
        return format_html(
            '<span style="font-size: 1.2em;">{}</span> <strong>{}</strong>',
            obj.country_flag,
            obj.country_code
        )
    country_display.short_description = 'Country'
    country_display.admin_order_field = 'country_code'
    
    def dau_display(self, obj):
        """Display DAU with formatting"""
        return f"{obj.dau:,}"
    dau_display.short_description = 'DAU'
    dau_display.admin_order_field = 'dau'
    
    def wau_display(self, obj):
        """Display WAU with formatting"""
        return f"{obj.wau:,}"
    wau_display.short_description = 'WAU'
    wau_display.admin_order_field = 'wau'
    
    def mau_display(self, obj):
        """Display MAU with formatting"""
        return format_html(
            '<strong style="color: #10B981;">{}</strong>',
            f"{obj.mau:,}"
        )
    mau_display.short_description = 'MAU'
    mau_display.admin_order_field = 'mau'

    def active_fcm_users_display(self, obj):
        """Display current users in this country with at least one active FCM token."""
        value = getattr(obj, 'active_fcm_users', 0)
        return format_html(
            '<strong style="color: #8B5CF6;">{}</strong>',
            f"{value:,}"
        )
    active_fcm_users_display.short_description = 'FCM Activos'
    active_fcm_users_display.admin_order_field = 'active_fcm_users'
    
    def total_users_display(self, obj):
        """Display phone-complete users in this country."""
        return f"{obj.total_users:,}"
    total_users_display.short_description = 'Phone Users'
    total_users_display.admin_order_field = 'total_users'
    
    def new_users_display(self, obj):
        """Display phone-complete signups captured on this date."""
        if obj.new_users_today > 0:
            return format_html(
                '<span style="color: #10B981;">+{}</span>',
                f"{obj.new_users_today:,}"
            )
        return '0'
    new_users_display.short_description = 'Phone Signups'
    new_users_display.admin_order_field = 'new_users_today'

    def mau_penetration_display(self, obj):
        """Display MAU as a share of the country user base."""
        ratio = Decimal(obj.mau) / Decimal(obj.total_users) if obj.total_users else Decimal('0')
        if ratio >= Decimal('0.30'):
            color = '#10B981'
        elif ratio >= Decimal('0.15'):
            color = '#F59E0B'
        else:
            color = '#EF4444'
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            f"{ratio:.1%}"
        )
    mau_penetration_display.short_description = 'MAU / Users'

    def active_fcm_penetration_display(self, obj):
        """Display current active FCM users as a share of the country user base."""
        active_fcm = getattr(obj, 'active_fcm_users', 0)
        ratio = Decimal(active_fcm) / Decimal(obj.total_users) if obj.total_users else Decimal('0')
        return format_html(
            '<span style="color: #8B5CF6;">{}</span>',
            f"{ratio:.1%}"
        )
    active_fcm_penetration_display.short_description = 'FCM / Users'

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['title'] = 'Country Metrics (Phone-Complete User Base)'
        return super().changelist_view(request, extra_context=extra_context)


@admin.register(FunnelEvent)
class FunnelEventAdmin(admin.ModelAdmin):
    list_display = (
        'created_at',
        'event_name',
        'source_type',
        'channel',
        'country',
        'ip_country',
        'platform',
        'user',
        'short_session_id',
        'properties_preview',
    )
    list_filter = ('event_name', 'source_type', 'channel', 'country', 'ip_country', 'platform', 'created_at')
    search_fields = ('event_name', 'source_type', 'channel', 'session_id', 'user__username', 'user__phone_number')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    readonly_fields = (
        'created_at',
        'event_name',
        'user',
        'session_id',
        'country',
        'ip_country',
        'platform',
        'source_type',
        'channel',
        'properties',
    )

    def has_add_permission(self, request):
        return False

    def short_session_id(self, obj):
        return (obj.session_id or '')[:12]
    short_session_id.short_description = 'Session'

    def properties_preview(self, obj):
        value = obj.properties or {}
        text = str(value)
        return text if len(text) <= 120 else f"{text[:117]}..."
    properties_preview.short_description = 'Properties'


@admin.register(FunnelDailyRollup)
class FunnelDailyRollupAdmin(admin.ModelAdmin):
    list_display = (
        'date',
        'event_name',
        'source_type',
        'channel',
        'cohort',
        'country',
        'platform',
        'count',
        'unique_users',
        'unique_sessions',
    )
    list_filter = ('event_name', 'source_type', 'channel', 'cohort', 'country', 'platform', 'date')
    search_fields = ('event_name', 'source_type', 'channel', 'cohort', 'country', 'platform')
    date_hierarchy = 'date'
    ordering = ('-date', 'event_name', 'country', 'platform')
    readonly_fields = (
        'date',
        'event_name',
        'country',
        'platform',
        'source_type',
        'channel',
        'cohort',
        'count',
        'unique_users',
        'unique_sessions',
        'created_at',
        'updated_at',
    )

    def has_add_permission(self, request):
        return False


class ProductWaitlistEntryAdmin(admin.ModelAdmin):
    """Who said "Sí, avísame" to a paid offer (Confío IA+, Cuenta inteligente),
    from which door, and whether they'd pay today: the probe's demand read."""

    list_display = ('created_at', 'product', 'door', 'trigger', 'would_pay', 'volume_range',
                    'funded', 'account_type', 'country', 'user', 'notified_at')
    list_filter = ('product', 'door', 'trigger', 'would_pay', 'funded', 'account_type', 'country')
    search_fields = ('user__username', 'user__phone_number')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    raw_id_fields = ('user',)
    readonly_fields = ('created_at', 'updated_at')


class LocalRailWaitlistEntryAdmin(admin.ModelAdmin):
    """Who is waiting for which rail — a "Próximamente" corridor or one
    blocked for their nationality. The list to notify when it opens; its
    size is the demand signal."""

    list_display = ('created_at', 'rail_id', 'kind', 'direction', 'country', 'user', 'notified_at')
    list_filter = ('kind', 'direction', 'country', 'rail_id', 'notified_at')
    search_fields = ('rail_id', 'user__username', 'user__phone_number')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    raw_id_fields = ('user',)
    readonly_fields = ('created_at',)


class UserActivityDayAdmin(admin.ModelAdmin):
    list_display = ('day', 'user', 'first_seen_at')
    list_filter = ('day',)
    search_fields = ('user__username', 'user__phone_number')
    date_hierarchy = 'day'
    ordering = ('-day', '-first_seen_at')
    raw_id_fields = ('user',)
    readonly_fields = ('user', 'day', 'first_seen_at')
    list_select_related = ('user',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class TrackedReferralAccountForm(forms.ModelForm):
    """Carries the version of the row the page showed: a save from a page
    opened before someone else's edit is refused rather than undoing it."""

    opened_version = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.updated_at:
            self.fields['opened_version'].initial = self.instance.updated_at.isoformat()

    def clean(self):
        from django.db import connection

        cleaned = super().clean()
        user = self.cleaned_data.get('user')
        # The locks need the admin's transaction; outside one (a script), skip them.
        locking = connection.in_atomic_block
        if locking and not self.instance.pk and user is not None:
            # Two staff adding the same user at once: the second waits here,
            # then the uniqueness check sees the first's row (a form error,
            # not a server error).
            from users.models import User
            User.all_objects.select_for_update(no_key=True).filter(pk=user.pk).exists()  # FK inserts don't wait
        opened = self.cleaned_data.get('opened_version')
        current = None
        if opened and self.instance.pk:
            rows = type(self.instance).objects.select_for_update() if locking else type(self.instance).objects
            # Locked until the admin's save commits: a concurrent save waits,
            # then sees this one's version and is refused.
            current = (rows
                       .filter(pk=self.instance.pk).values_list('updated_at', flat=True).first())
        if current and opened != current.isoformat():
            raise forms.ValidationError('This account changed after you opened it (maybe by your own earlier '
                                        'save): reload the page and make your change again.')
        return cleaned


class TrackedReferralAccountAdmin(admin.ModelAdmin):
    """Referral links Confío drives itself (founder, UGC creators, official
    accounts). Each gets its own row in the dashboard's referral funnel instead
    of counting as user referrals.

    The cohort is the label stored on rollups and referrals, so it, the user
    and the kind are fixed once added, and rows are deactivated, never deleted
    (a deleted account's history would be counted as user referrals)."""

    list_display = ('tracked_username', 'kind', 'cohort', 'is_active', 'deactivated_at', 'note', 'created_at')
    list_filter = ('kind', 'is_active')
    list_select_related = ('user',)
    search_fields = ('user__username', 'cohort', 'note')
    raw_id_fields = ('user',)
    actions = ('relabel_history',)
    form = TrackedReferralAccountForm

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == 'user' and field is not None:
            # The lookup popup lists deleted users too; picking one says why.
            field.error_messages['invalid_choice'] = 'This user is deleted (or does not exist).'
        return field

    @admin.display(description='Username', ordering='user__username')
    def tracked_username(self, obj):
        return f'@{obj.username}'

    def get_readonly_fields(self, request, obj=None):
        if obj:
            # A superuser can correct the earlier inactive periods (an untick by mistake).
            fixed = ('user', 'kind', 'cohort', 'created_at', 'updated_at')
            return fixed if request.user.is_superuser else (*fixed, 'inactive_periods')
        # Added active (unticked when the partnership ends).
        return ('cohort', 'is_active', 'deactivated_at', 'inactive_periods', 'created_at', 'updated_at')

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # Events keep the cohort they had at the time; the relabel catches
        # referrals other processes filed with their cached list meanwhile.
        if not change or {'is_active', 'deactivated_at', 'inactive_periods'} & set(form.changed_data):
            from django.contrib import messages

            from users.funnel import BUILTIN_COHORTS

            if not obj.cohort or obj.cohort in BUILTIN_COHORTS:
                self.message_user(
                    request,
                    f'Not re-labeled: @{obj.username} carries an empty or built-in label (set outside the '
                    'admin), so the funnel ignores it. The label can only be fixed in the database.',
                    messages.WARNING,
                )
            else:
                self._enqueue_relabel(request, [obj])
        if change and obj.is_active and 'is_active' in form.changed_data:
            from django.contrib import messages

            self.message_user(
                request,
                f'Reactivated: only links with the current name @{obj.username} are matched. If the '
                'name changed while inactive, clicks on links with an older name stay user referrals.',
                messages.WARNING,
            )

    @admin.action(description='Re-label the last 90 days of funnel data with the current list',
                  permissions=['change'])
    def relabel_history(self, request, queryset):
        from django.contrib import messages

        from users.funnel import BUILTIN_COHORTS

        accounts = list(queryset.select_related('user'))
        ignored = [a for a in accounts if not a.cohort or a.cohort in BUILTIN_COHORTS]
        if ignored:
            self.message_user(
                request,
                f'Not re-labeled: {", ".join("@" + a.username for a in ignored)} '
                f'{"carries" if len(ignored) == 1 else "carry"} an empty or built-in label '
                '(set outside the admin), so the funnel ignores them. The label can only be fixed in the database.',
                messages.WARNING,
            )
        accounts = [a for a in accounts if a not in ignored]
        if accounts:
            self._enqueue_relabel(request, accounts)

    def _enqueue_relabel(self, request, accounts):
        from django.contrib import messages
        from django.db import transaction

        from users.funnel import TRACKED_RELABEL_DELAY_SECONDS
        from users.tasks import relabel_tracked_referral_history

        account_ids = [account.pk for account in accounts]

        names = ", ".join("@" + a.username for a in accounts)
        command = 'manage.py relabel_tracked_referrals ' + ' '.join(f'--account-id {i}' for i in account_ids)

        def enqueue():
            # After commit, and after every process's cached list has expired.
            # (Messages are stored with the response, so they still show.)
            try:
                relabel_tracked_referral_history.apply_async(
                    args=[account_ids], countdown=TRACKED_RELABEL_DELAY_SECONDS)
            except Exception:
                logger.exception('could not queue tracked referral relabel for accounts %s; run %s',
                                 account_ids, command)
                self.message_user(
                    request,
                    f'Could not queue the re-label of {names}. Run "Re-label the last 90 days" again later, '
                    f'or `{command}` on the server.',
                    messages.ERROR,
                )
                return
            self.message_user(
                request,
                f'Asked for the last 90 days of {names} to be re-labeled in the background (in a few '
                'minutes, after the analytics queue). If the dashboard has not moved in an hour, run "Re-label the last 90 '
                'days" again, or `manage.py relabel_tracked_referrals` on the server.',
                messages.INFO,
            )

        transaction.on_commit(enqueue)
