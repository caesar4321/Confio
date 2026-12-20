"""
Analytics models for tracking DAU/WAU/MAU metrics over time

This module provides historical snapshots of user activity metrics for:
- Time-series analysis and growth tracking
- PMF (Product-Market Fit) evaluation
- Investor reporting and analytics
- Feature impact analysis (before/after comparisons)
- Geographic expansion insights

All metrics are calculated from the centralized last_activity_at field
in the User model (see users/activity_tracking.py).
"""

from django.db import models
from django.utils import timezone
from django.core.validators import MinValueValidator
from decimal import Decimal


class DailyMetrics(models.Model):
    """
    Daily snapshot of platform-wide activity metrics
    
    Captures DAU/WAU/MAU at a specific point in time for historical analysis.
    This enables tracking growth rates, engagement trends, and feature impact.
    
    Snapshots are typically captured daily at 3:00 AM UTC via Celery Beat.
    """
    
    # Snapshot metadata
    date = models.DateField(
        unique=True,
        db_index=True,
        help_text="Date of this metrics snapshot (typically yesterday)"
    )
    
    # Core activity metrics
    dau = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Daily Active Users - users active in last 24 hours"
    )
    wau = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Weekly Active Users - users active in last 7 days"
    )
    mau = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Monthly Active Users - users active in last 30 days"
    )
    
    # User growth metrics
    total_users = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Total registered users as of this date"
    )
    new_users_today = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0)],
        help_text="New user signups on this date"
    )
    
    # Engagement metrics
    dau_mau_ratio = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        validators=[MinValueValidator(Decimal('0'))],
        help_text="DAU/MAU ratio - engagement indicator (0.0 to 1.0)"
    )
    
    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When this snapshot was created"
    )
    
    class Meta:
        ordering = ['-date']
        verbose_name = "Daily Metrics"
        verbose_name_plural = "Daily Metrics"
        indexes = [
            models.Index(fields=['-date']),
            models.Index(fields=['created_at']),
        ]
    
    def __str__(self):
        return f"Metrics for {self.date}: DAU={self.dau:,} WAU={self.wau:,} MAU={self.mau:,}"
    
    @property
    def dau_wau_ratio(self):
        """Calculate DAU/WAU ratio"""
        if self.wau == 0:
            return Decimal('0')
        return Decimal(self.dau) / Decimal(self.wau)
    
    @property
    def wau_mau_ratio(self):
        """Calculate WAU/MAU ratio"""
        if self.mau == 0:
            return Decimal('0')
        return Decimal(self.wau) / Decimal(self.mau)
    
    def get_growth_rate(self, days_back=7):
        """
        Calculate growth rate compared to N days ago
        
        Args:
            days_back: Number of days to look back for comparison
            
        Returns:
            Decimal: Growth rate as percentage (e.g., 15.5 for 15.5% growth)
        """
        from datetime import timedelta
        
        comparison_date = self.date - timedelta(days=days_back)
        try:
            previous = DailyMetrics.objects.get(date=comparison_date)
            if previous.mau == 0:
                return Decimal('0')
            
            growth = ((self.mau - previous.mau) / previous.mau) * 100
            return Decimal(str(growth)).quantize(Decimal('0.01'))
        except DailyMetrics.DoesNotExist:
            return None


class CountryMetrics(models.Model):
    """
    Daily snapshot of country-specific activity metrics
    
    Tracks DAU/WAU/MAU by country for geographic expansion analysis.
    Country is the user's residence country (User.country).
    
    This enables:
    - Identifying high-growth markets
    - Comparing engagement across countries
    - Evaluating market penetration
    - Planning geographic expansion
    """
    
    # Snapshot metadata
    date = models.DateField(
        db_index=True,
        help_text="Date of this metrics snapshot"
    )
    country_code = models.CharField(
        max_length=2,
        db_index=True,
        help_text="ISO 3166-1 alpha-2 country code (e.g., VE, AR, CO)"
    )
    
    # Country-specific activity metrics
    dau = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Daily Active Users from this country"
    )
    wau = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Weekly Active Users from this country"
    )
    mau = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Monthly Active Users from this country"
    )
    
    # Country user base
    total_users = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Total registered users from this country"
    )
    new_users_today = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0)],
        help_text="New signups from this country on this date"
    )
    
    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When this snapshot was created"
    )
    
    class Meta:
        ordering = ['-date', 'country_code']
        verbose_name = "Country Metrics"
        verbose_name_plural = "Country Metrics"
        unique_together = [['date', 'country_code']]
        indexes = [
            models.Index(fields=['-date', 'country_code']),
            models.Index(fields=['country_code', '-date']),
            models.Index(fields=['created_at']),
        ]
    
    def __str__(self):
        return f"{self.country_code} on {self.date}: DAU={self.dau:,} MAU={self.mau:,}"
    
    @property
    def dau_mau_ratio(self):
        """Calculate DAU/MAU ratio for this country"""
        if self.mau == 0:
            return Decimal('0')
        return Decimal(self.dau) / Decimal(self.mau)
    
    @property
    def country_name(self):
        """Get country name from country code"""
        from users.country_codes import COUNTRY_CODES
        for country in COUNTRY_CODES:
            if country[2] == self.country_code:
                return country[0]
        return self.country_code
    
    @property
    def country_flag(self):
        """Get country flag emoji"""
        # Map of country codes to flag emojis
        flags = {
            'VE': '🇻🇪', 'CO': '🇨🇴', 'AR': '🇦🇷', 'PE': '🇵🇪', 'CL': '🇨🇱',
            'BR': '🇧🇷', 'MX': '🇲🇽', 'US': '🇺🇸', 'DO': '🇩🇴', 'PA': '🇵🇦',
            'EC': '🇪🇨', 'BO': '🇧🇴', 'UY': '🇺🇾', 'PY': '🇵🇾', 'GT': '🇬🇹',
            'HN': '🇭🇳', 'SV': '🇸🇻', 'NI': '🇳🇮', 'CR': '🇨🇷', 'CU': '🇨🇺',
        }
        return flags.get(self.country_code, '🌐')


# ---------------------------------------------------------------------------
# Funnel tracking (Invitar y Enviar + referral loop)
# ---------------------------------------------------------------------------
#
# Design notes:
# - FunnelEvent is the raw per-event stream. One row per occurrence.
# - We keep 90 days of raw rows and roll up nightly into FunnelDailyRollup.
# - Emissions from mutations MUST be fire-and-forget via
#   users.funnel.emit_event() to avoid coupling financial paths to analytics.
# - `user` is nullable so we can capture pre-signup events (e.g. /invite link
#   click from Cloudflare Worker where only an IP/session fingerprint exists).
# - `session_id` lets us stitch pre-signup → signup → first_deposit without a
#   user FK.
# - `properties` is intentionally JSON for schema flexibility; structured
#   fields that we filter on (country, platform, source_type, channel,
#   event_name) are columns.


class FunnelEvent(models.Model):
    """Raw per-event stream for funnel analysis.

    Retention: 90 days. A nightly Celery job rolls up into FunnelDailyRollup
    and deletes rows older than the retention window, except a day's rows of
    a funnel that was never rolled up that day (kept, with an error logged
    each night, up to 180 days, so ops can re-run the day).
    """

    # Canonical event names. Kept as free-form CharField (not choices) so new
    # events can be added without a migration, but document them here:
    #   invite_submitted      — on-chain escrow created (SubmitInviteForPhone)
    #   whatsapp_share_tapped — user tapped the WhatsApp share button
    #   invite_link_clicked   — click attributable to a send-and-invite share
    #   referral_link_clicked — generic /invite/{USERNAME} hit on Cloudflare Worker
    #   signup_completed      — authenticated user reached referral attach step
    #   referral_attached     — referral relationship was persisted
    #   invite_claimed        — recipient claimed escrow (ClaimInviteForPhone)
    #   first_send            — user's first outbound send of any kind
    #   first_deposit         — user's first successful on-ramp (Koywe, etc.)
    #   financiera_whatsapp_tapped — user tapped WhatsApp on a financiera
    #                           listing (properties: financiera_id, surface)

    event_name = models.CharField(
        max_length=64,
        db_index=True,
        help_text="Canonical event name, e.g. 'invite_submitted'",
    )

    user = models.ForeignKey(
        'users.User',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='funnel_events',
        help_text="Authenticated user, if any. NULL for pre-signup events.",
    )

    session_id = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
        help_text=(
            "Opaque session/fingerprint id for stitching pre-signup events "
            "to post-signup ones. Typically the Worker's IP-referral key or "
            "a client-generated UUID."
        ),
    )

    country = models.CharField(
        max_length=2,
        blank=True,
        db_index=True,
        help_text="ISO 3166-1 alpha-2; empty if unknown.",
    )

    ip_country = models.CharField(
        max_length=2,
        blank=True,
        db_index=True,
        help_text=(
            "ISO 3166-1 alpha-2 estimated from the request IP, "
            "as opposed to `country` (declared or phone). Empty if "
            "unknown. Never the IP itself."
        ),
    )

    platform = models.CharField(
        max_length=16,
        blank=True,
        help_text="'ios', 'android', 'web', or empty.",
    )

    source_type = models.CharField(
        max_length=32,
        blank=True,
        db_index=True,
        help_text="Attribution bucket such as 'send_invite', 'referral_link', or 'install_referrer'.",
    )

    channel = models.CharField(
        max_length=32,
        blank=True,
        db_index=True,
        help_text="Acquisition/share channel such as 'whatsapp', 'instagram', 'youtube', or 'tiktok'.",
    )

    properties = models.JSONField(
        default=dict,
        blank=True,
        help_text="Event-specific payload. Keep small; not indexed.",
    )

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['event_name', 'created_at']),
            models.Index(fields=['country', 'event_name', 'created_at']),
            models.Index(fields=['ip_country', 'event_name', 'created_at']),
            models.Index(fields=['source_type', 'event_name', 'created_at']),
            models.Index(fields=['channel', 'event_name', 'created_at']),
            models.Index(fields=['user', 'event_name']),
            models.Index(fields=['session_id', 'event_name']),
        ]
        verbose_name = "Funnel Event"
        verbose_name_plural = "Funnel Events (raw, 90d)"

    def __str__(self):
        who = self.user_id or f"session:{self.session_id[:8]}" or 'anon'
        return f"{self.event_name} · {self.source_type or '??'}/{self.channel or '??'} · {self.country or '??'} · {who}"


class FunnelDailyRollup(models.Model):
    """Daily aggregate of FunnelEvent, segmented by country + platform + attribution.

    One row per (date, event_name, country, platform, source_type, channel, cohort).
    Built by nightly Celery job from the raw stream before raw rows are purged.
    """

    date = models.DateField(db_index=True)
    event_name = models.CharField(max_length=64, db_index=True)
    country = models.CharField(max_length=2, blank=True)
    platform = models.CharField(max_length=16, blank=True)
    source_type = models.CharField(max_length=32, blank=True)
    channel = models.CharField(max_length=32, blank=True)
    cohort = models.CharField(
        max_length=32,
        blank=True,
        db_index=True,
        help_text=(
            "Low-cardinality funnel cohort, e.g. 'creator_julianmoonluna', a tracked "
            "account's 'ugc_…'/'official_…', 'paid_ads', 'user_driven', 'send_invite', or 'unknown'."
        ),
    )

    count = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Total events on this date/segment.",
    )
    unique_users = models.IntegerField(
        validators=[MinValueValidator(0)],
        help_text="Distinct authenticated users. Pre-signup events not counted here.",
    )
    unique_sessions = models.IntegerField(
        validators=[MinValueValidator(0)],
        default=0,
        help_text="Distinct session_ids (includes pre-signup).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['date', 'event_name', 'country', 'platform', 'source_type', 'channel', 'cohort'],
                name='unique_funnel_rollup',
            ),
        ]
        indexes = [
            models.Index(fields=['-date', 'event_name']),
            models.Index(fields=['event_name', 'country', '-date']),
            models.Index(fields=['event_name', 'source_type', 'channel', '-date']),
            models.Index(
                fields=['event_name', 'source_type', 'cohort', '-date'],
                name='users_funne_ev_so_co_5c6_idx',
            ),
        ]
        verbose_name = "Funnel Daily Rollup"
        verbose_name_plural = "Funnel Daily Rollups"

    def __str__(self):
        seg = (
            f"{self.country or '??'}/{self.platform or '??'}/"
            f"{self.source_type or '??'}/{self.channel or '??'}/{self.cohort or '??'}"
        )
        return f"{self.date} · {self.event_name} · {seg} · {self.count}"


class UserActivityDay(models.Model):
    """One row per member per day they used the app (D1/D7 retention).

    User.last_activity_at only keeps the latest visit, so a D7 return erases
    whether the member came back on D1. Written by users.activity_tracking
    alongside last_activity_at. `day` is the calendar day in
    ACTIVITY_DAY_TZ (America/La_Paz, UTC-4), so a LATAM evening is not split
    across two UTC days.
    """

    user = models.ForeignKey(
        'users.User',
        on_delete=models.CASCADE,
        related_name='activity_days',
    )
    day = models.DateField(db_index=True)
    first_seen_at = models.DateTimeField(help_text="First activity of the day.")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'day'], name='unique_user_activity_day'),
        ]
        ordering = ['-day']

    def __str__(self):
        return f"{self.user_id} @ {self.day}"


class TrackedReferralAccount(models.Model):
    """A referral link Confío itself drives: the founder, a UGC creator it works
    with, or an official brand account. Its referrals are their own funnel
    cohort, so the brand's own acquisition never counts as user-driven (peer)
    referrals.

    Tracked by user, not by name: the link's code is the user's current
    username. While deactivated, the account's referrals count as user
    referrals; what came before keeps the account's cohort.
    Managed in the admin; users.funnel reads it (cached) to classify events.
    """

    KIND_CREATOR = 'creator'
    KIND_UGC = 'ugc_creator'
    KIND_OFFICIAL = 'official'
    KIND_CHOICES = [
        (KIND_CREATOR, 'Creator (founder)'),
        (KIND_UGC, 'UGC creator'),
        (KIND_OFFICIAL, 'Official Confío account'),
    ]
    COHORT_PREFIX = {KIND_CREATOR: 'creator_', KIND_UGC: 'ugc_', KIND_OFFICIAL: 'official_'}

    user = models.OneToOneField(
        'users.User',
        on_delete=models.PROTECT,
        related_name='tracked_referral_account',
        help_text="The Confío user whose referral link is tracked (the link's code is their username).",
    )
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default=KIND_UGC)
    cohort = models.CharField(
        max_length=32,
        unique=True,
        blank=True,
        help_text=(
            "Funnel cohort name stored on rollups and referrals. Made from the kind and "
            "username when added and never changed after, so history keeps its label."
        ),
    )
    is_active = models.BooleanField(
        default=True,
        help_text=(
            "Untick when the partnership ends: from then on their referrals count as user "
            "referrals, and everything before keeps this account's row. Ticking it again "
            "tracks them from then on; the time in between stays user referrals."
        ),
    )
    deactivated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When the partnership ended: referrals from then on are user referrals. Set to now "
            "when unticked; can be back-dated (not in the future)."
        ),
    )
    inactive_periods = models.JSONField(
        default=list,
        blank=True,
        help_text="Earlier times it was inactive, as [start, end] ISO timestamps; set on reactivation.",
    )
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['kind', 'cohort']
        verbose_name = 'Tracked referral account'
        verbose_name_plural = 'Tracked referral accounts'

    def __str__(self):
        return f'@{self.username} ({self.get_kind_display()})'

    @property
    def username(self) -> str:
        return self.user.username if self.user_id else ''

    @classmethod
    def locks_username(cls, user_id) -> bool:
        """An active tracked account keeps its username: its shared invite
        links carry it. Every rename path checks this. Once the partnership
        has ended the user may rename (their earlier referrals still match by
        user; only old links' clicks in a later re-label lose the label).
        Any active row locks, even one the funnel ignores for its label (a raw
        write): keeping a name longer than needed is the safe side."""
        return bool(cls.username_lock_reason(user_id))

    @classmethod
    def username_lock_reason(cls, user_id):
        """Why the username can't change now: 'tracked', 'unreadable' (the
        list can't be read: fails closed), or None (free to change)."""
        if not user_id:
            return None
        from django.db import Error as DbError, transaction
        from django.db.transaction import TransactionManagementError

        try:
            with transaction.atomic():  # a savepoint: a failed read leaves the caller's transaction usable
                return 'tracked' if cls.objects.filter(user_id=user_id, is_active=True).exists() else None
        # Error, not DatabaseError: a dropped connection's InterfaceError too.
        except (DbError, TransactionManagementError):  # also inside a caller's already-broken transaction
            # Can't tell: keep the name (a rename can wait; a sign-in must not fail).
            import logging
            logging.getLogger(__name__).exception('could not read tracked referral accounts')
            return 'unreadable'

    @property
    def referral_code(self) -> str:
        from users.funnel import normalize_referral_code

        return normalize_referral_code(self.username)

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.user_id and self._state.adding:  # the user is fixed once added
            from django.contrib.auth import get_user_model

            username = (self.user.username or '').strip()
            if not username or username.lower().startswith('inversor_'):
                raise ValidationError({'user': 'This user has no username of their own, so no referral link to track.'})
            if getattr(self.user, 'deleted_at', None):
                raise ValidationError({'user': 'This user is deleted.'})
            if self.user.username != username.lstrip('@').strip():
                # Other users' renames are only checked against plain names.
                raise ValidationError({'user': 'This username has spaces or a leading @ (an old name): have it '
                                               'renamed to the plain name first.'})
            from users.funnel import code_iregex

            # As the funnel reads names (case, surrounding spaces, leading '@'s don't count).
            if get_user_model().all_objects.filter(username__iregex=code_iregex(username.lstrip('@').strip())).exclude(
                    pk=self.user_id).exists():
                raise ValidationError({'user': 'Another user (possibly deleted) has a username the funnel reads as '
                                               'the same code (other case, spaces or a leading @), so their links '
                                               'could not be told apart.'})
        if self._state.adding and not self.is_active:
            # Not keyed to the field: it is read-only on the admin's add form.
            raise ValidationError('Add the account active; untick it when the partnership ends.')
        self.inactive_periods = self.inactive_periods or []  # an emptied field
        stored = None
        if not self._state.adding:
            stored = (TrackedReferralAccount.objects.filter(pk=self.pk)
                      .values('is_active', 'deactivated_at', 'inactive_periods').first())

        def _to_second(moment):  # the admin's date widget drops microseconds
            return moment.replace(microsecond=0) if moment else moment

        date_changed = stored is None or _to_second(self.deactivated_at) != _to_second(stored['deactivated_at'])
        from users.funnel import CLOCK_SKEW

        if date_changed and self.deactivated_at and self.deactivated_at > timezone.now() + CLOCK_SKEW:
            raise ValidationError({'deactivated_at': 'The end of the partnership cannot be in the future.'})
        if date_changed and self.deactivated_at and self.deactivated_at > timezone.now():
            self.deactivated_at = timezone.now()  # a browser clock a little ahead ("Now"): now
        # Only what this edit changes is checked: a bad value a raw write left
        # must not block an unrelated edit (save() repairs a leftover date).
        if self.inactive_periods and (stored is None or self.inactive_periods != stored['inactive_periods']):
            from users.funnel import parse_period_moment

            # Not keyed to the field: it is read-only for non-superusers.
            try:
                periods = [(parse_period_moment(start), parse_period_moment(end)) for start, end in self.inactive_periods]
            except (TypeError, ValueError):
                raise ValidationError('Inactive periods: a list of [start, end] ISO timestamps with a '
                                      'timezone, e.g. ["2026-01-01T00:00:00+00:00", "2026-02-01T00:00:00Z"] '
                                      '(a superuser can correct them).')
            if any(not start < end or end > timezone.now() + CLOCK_SKEW for start, end in periods):
                raise ValidationError('Inactive periods: each needs start before end, not in the future.')
        if self.is_active and stored and not stored['is_active'] and self.inactive_periods:
            # Reactivating appends a period: the list it goes to must be readable.
            from users.funnel import parse_period_moment

            try:
                [(parse_period_moment(start), parse_period_moment(end)) for start, end in self.inactive_periods]
            except (TypeError, ValueError):
                raise ValidationError('The stored inactive periods cannot be read: a superuser must '
                                      'correct them before this account is reactivated.')
        if self.is_active and self.deactivated_at and stored and stored['is_active'] and date_changed:
            # An end date typed on an active row (reactivating is untick → tick).
            raise ValidationError({'deactivated_at': 'Untick "active" to set when the partnership ended.'})

    def _cohort_candidates(self):
        import re

        # A name with no ASCII letter or digit falls back to the user id.
        name = re.sub(r'[^a-z0-9_]+', '', self.username.lower())
        if not name.strip('_'):
            name = f'u{self.user_id}'
        base = (self.COHORT_PREFIX.get(self.kind, 'ugc_') + name)[:32]
        yield base
        n = 2
        while True:
            suffix = f'_{n}'
            yield base[:32 - len(suffix)] + suffix
            n += 1

    def save(self, *args, **kwargs):
        from django.db import IntegrityError, transaction

        if kwargs.get('update_fields') is not None:
            if not kwargs['update_fields']:
                return super().save(*args, **kwargs)  # saves nothing: change nothing either
            if not {'is_active', 'deactivated_at', 'inactive_periods'} & set(kwargs['update_fields']):
                # Not a tracking change: this copy's tracking fields may be stale,
                # so they're neither derived nor written.
                kwargs['update_fields'] = {*kwargs['update_fields'], 'updated_at'}
                return super().save(*args, **kwargs)
        self.inactive_periods = self.inactive_periods or []
        # The stored row, read once: (is_active, deactivated_at), or None when adding.
        stored = None if self._state.adding else (
            TrackedReferralAccount.objects.filter(pk=self.pk).values_list('is_active', 'deactivated_at').first())
        was_active, kept = stored or (None, None)
        was_inactive = stored is not None and not was_active
        if self._state.adding:
            if self.is_active:
                self.deactivated_at = None  # a new active row has ended nothing
        elif self.deactivated_at is not None:
            if kept and kept.replace(microsecond=0) == self.deactivated_at.replace(microsecond=0):
                # The same date to the second (the admin widget's precision) keeps the stored one.
                self.deactivated_at = kept
                if was_active and not self.is_active:
                    # Unticked with a leftover date (a raw write) posted back
                    # unchanged: it ends now, not on that stale date.
                    self.deactivated_at = timezone.now()
            if self.is_active and was_active:
                self.deactivated_at = None  # an end date set on an active row: nothing ended
        elif was_inactive:
            # Clearing the date on a row that was inactive keeps the date it had.
            if kept is None and self.is_active:
                # Inactive with no date counted as never tracked: keep that span
                # (an account's links count from before it was added, so from the start).
                from users.funnel import START_OF_TIME
                self.deactivated_at = START_OF_TIME
            else:
                self.deactivated_at = kept
        if self.is_active and self.deactivated_at is not None:
            # Reactivated: the inactive time stays user referrals (none if the
            # stored end date was in the future: nothing ended yet).
            now = timezone.now()
            start = self.deactivated_at
            from users.funnel import CLOCK_SKEW

            if start > now + CLOCK_SKEW:
                # A future end date (a raw write) counted as never tracked
                # while inactive, like a dateless row: that span stays so.
                from users.funnel import START_OF_TIME
                start = START_OF_TIME
            else:
                # Within the clock allowance: an ordinary end date, as the funnel reads it.
                start = min(start, now)
            if start >= now:
                pass  # nothing ended yet (an end date within the clock allowance): no period
            elif isinstance(self.inactive_periods, list):
                self.inactive_periods = [*self.inactive_periods, [start.isoformat(), now.isoformat()]]
            else:
                # Not a list (a raw write; the admin refuses this): left as it
                # is, so the account stays untracked and the dashboard says so.
                import logging
                logging.getLogger(__name__).error(
                    'tracked referral account %s reactivated over unreadable inactive_periods', self.cohort)
            self.deactivated_at = None
        elif not self.is_active and self.deactivated_at is None and not was_inactive and not self._state.adding:
            # Unticked now. (A row already inactive with no date, from a raw
            # update, stays untracked throughout until someone sets the date.)
            self.deactivated_at = timezone.now()
        if kwargs.get('update_fields') is not None:
            # These follow is_active: a partial save must write them all.
            # (updated_at too: the admin's stale-page check compares it.)
            kwargs['update_fields'] = {*kwargs['update_fields'], 'is_active', 'deactivated_at', 'inactive_periods',
                                       'updated_at'}
        if self.cohort or not self._state.adding:
            # (cohort is unique, so at most one row can carry an empty label;
            # only a raw write makes one.) Only a new row is given a label: one a raw write left empty stays
            # empty (ignored) rather than starting to count without a re-label.
            return super().save(*args, **kwargs)
        # The cohort must be unique: take the first free name; a concurrent
        # add that takes it first makes this insert retry with the next one.
        taken = set(TrackedReferralAccount.objects.exclude(pk=self.pk).values_list('cohort', flat=True))
        # Nor a label already in history (an account removed outside the
        # admin): its past must not become the new account's row.
        from django.db.models import Q

        from achievements.models import UserReferral

        prefixes = Q()
        for prefix in set(self.COHORT_PREFIX.values()):
            prefixes |= Q(cohort__startswith=prefix)
        taken |= set(UserReferral.all_objects.filter(prefixes).order_by().values_list('cohort', flat=True).distinct())
        taken |= set(FunnelDailyRollup.objects.filter(prefixes).order_by().values_list('cohort', flat=True).distinct())
        for attempt, candidate in enumerate(c for c in self._cohort_candidates() if c not in taken):
            self.cohort = candidate
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                self.cohort = ''  # a retried save() picks a label again
                if attempt >= 5 or TrackedReferralAccount.objects.filter(user_id=self.user_id).exclude(pk=self.pk).exists():
                    raise
                continue
            except Exception:
                self.cohort = ''  # a retried save() picks a label again
                raise
