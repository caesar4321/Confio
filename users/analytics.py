"""
Analytics calculation functions for DAU/WAU/MAU metrics

This module provides the core calculation logic for user activity metrics.
All calculations are based on the centralized last_activity_at field in the User model.

Usage:
    from users.analytics import calculate_dau, calculate_wau, calculate_mau
    
    dau = calculate_dau()  # Yesterday's DAU
    wau = calculate_wau()  # Yesterday's WAU
    mau = calculate_mau()  # Yesterday's MAU
"""

from django.utils import timezone
from django.db.models import Count, Q
from datetime import date, timedelta, datetime, timezone as dt_timezone
from decimal import Decimal
import logging

logger = logging.getLogger(__name__)

try:
    import pytz  # type: ignore
except ImportError:  # pragma: no cover - depends on runtime environment
    pytz = None

if pytz is not None:
    ARG_TZ = pytz.timezone('America/Argentina/Buenos_Aires')
    UTC_TZ = pytz.UTC
else:
    from zoneinfo import ZoneInfo
    ARG_TZ = ZoneInfo('America/Argentina/Buenos_Aires')
    UTC_TZ = dt_timezone.utc


def _localize_arg(naive_dt: datetime) -> datetime:
    """Attach Argentina timezone to a naive datetime for DB window math."""
    if pytz is not None:
        return ARG_TZ.localize(naive_dt)
    return naive_dt.replace(tzinfo=ARG_TZ)


def _users():
    """Users for every metric: Google Play pre-launch robots are not users."""
    from users.models import User

    from django.conf import settings
    from django.db.models.functions import Lower
    from security.models import UserBan
    from users.models import TrackedReferralAccount
    ids = set()
    for raw in (getattr(settings, 'ADMIN_METRICS_EXCLUDED_USER_IDS', '4,5'),
                getattr(settings, 'PAID_OFFER_PREVIEW_USER_IDS', '')):
        ids.update(int(p) for p in str(raw or '').split(',') if p.strip().isdigit())
    managed = TrackedReferralAccount.objects.filter(cohort__in=(
        'official_confio4world', 'official_confio4brasil', 'creator_julianmoonluna'),
        user_id__isnull=False).values('user_id')
    return (User.objects.filter(is_active=True, deleted_at__isnull=True, is_platform_test_account=False,
                                is_staff=False, is_superuser=False)
            .alias(metric_handle=Lower('username'))
            .exclude(metric_handle__in=['julianmoonluna', 'julianmoonluna_', 'confio4world', 'confio4brasil'])
            .exclude(pk__in=ids).exclude(pk__in=managed)
            .exclude(pk__in=UserBan.objects.filter(user_id__isnull=False).values('user_id')))


def get_real_users_queryset():
    """
    Return the canonical "real users" queryset.

    Real users finished signup (User.onboarded_at): the phone step on builds
    that asked for it, first arrival at Home with a wallet on phone-less ones.
    Phone holders were backfilled at their signup time, so the series is
    continuous across the switch.
    """
    return _users().filter(onboarded_at__isnull=False)


def get_argentina_day_bounds(target_date):
    """
    Return UTC datetime bounds for a calendar day in Argentina time.
    """
    naive_start = datetime.combine(target_date, datetime.min.time())
    start_arg = _localize_arg(naive_start)
    start_time = start_arg.astimezone(UTC_TZ)

    naive_end = datetime.combine(target_date, datetime.max.time())
    end_arg = _localize_arg(naive_end)
    end_time = end_arg.astimezone(UTC_TZ)

    return start_time, end_time


def count_all_signups_for_date(target_date):
    """
    Count all account creations for the given Argentina calendar date.
    """
    from users.models import User

    start_time, end_time = get_argentina_day_bounds(target_date)
    return _users().filter(created_at__gte=start_time, created_at__lte=end_time).count()


def count_cohort_onboarded_for_date(target_date):
    """Of the accounts CREATED on the given Argentina date, how many have
    finished signup (whenever they did): the numerator of the creation
    cohort's completion rate, on the same date base as
    count_all_signups_for_date."""
    start_time, end_time = get_argentina_day_bounds(target_date)
    return get_real_users_queryset().filter(created_at__gte=start_time, created_at__lte=end_time).count()


def count_real_signups_for_date(target_date, country_code=None):
    """
    Count signups FINISHED on the given Argentina calendar date: dated by
    onboarded_at, so someone who created an account months ago and finishes
    today counts today, not on a day already reported.
    """
    start_time, end_time = get_argentina_day_bounds(target_date)
    queryset = get_real_users_queryset().filter(onboarded_at__gte=start_time, onboarded_at__lte=end_time)
    if country_code:
        queryset = queryset.filter(country=country_code)
    return queryset.count()


def calculate_dau(target_date=None):
    """
    Calculate Daily Active Users for a specific date
    
    Args:
        target_date: Date to calculate DAU for (defaults to yesterday)
        
    Returns:
        int: Number of users active in the 24 hours ending at target_date
        
    Example:
        >>> calculate_dau(date(2025, 12, 6))
        2917
    """
    from users.models import User
    
    if target_date is None:
        # Default to yesterday in Argentina time
        now_arg = timezone.now().astimezone(ARG_TZ)
        target_date = (now_arg - timedelta(days=1)).date()
    
    # Convert date to datetime range in Argentina time
    naive_start = datetime.combine(target_date, datetime.min.time())
    start_time_arg = _localize_arg(naive_start)
    start_time = start_time_arg.astimezone(UTC_TZ)

    naive_end = datetime.combine(target_date, datetime.max.time())
    end_time_arg = _localize_arg(naive_end)
    end_time = end_time_arg.astimezone(UTC_TZ)
    
    dau = _users().filter(
        onboarded_at__isnull=False,
        last_activity_at__gte=start_time,
        last_activity_at__lte=end_time
    ).count()
    
    logger.debug(f"DAU for {target_date}: {dau}")
    return dau


def calculate_wau(target_date=None):
    """
    Calculate Weekly Active Users for a specific date
    
    Args:
        target_date: Date to calculate WAU for (defaults to yesterday)
        
    Returns:
        int: Number of users active in the 7 days ending at target_date
        
    Example:
        >>> calculate_wau(date(2025, 12, 6))
        5234
    """
    from users.models import User
    
    if target_date is None:
        now_arg = timezone.now().astimezone(ARG_TZ)
        target_date = (now_arg - timedelta(days=1)).date()
    
    # Convert date to datetime range in Argentina time
    # WAU: End of today back 7 days
    naive_end = datetime.combine(target_date, datetime.max.time())
    end_time_arg = _localize_arg(naive_end)
    end_time = end_time_arg.astimezone(UTC_TZ)
    
    # Start: 6 days ago start of day (total 7 days including today)
    start_date = target_date - timedelta(days=6)
    naive_start = datetime.combine(start_date, datetime.min.time())
    start_time_arg = _localize_arg(naive_start)
    start_time = start_time_arg.astimezone(UTC_TZ)
    
    wau = _users().filter(
        onboarded_at__isnull=False,
        last_activity_at__gte=start_time,
        last_activity_at__lte=end_time
    ).count()
    
    logger.debug(f"WAU for {target_date}: {wau}")
    return wau


def calculate_mau(target_date=None):
    """
    Calculate Monthly Active Users for a specific date
    
    Args:
        target_date: Date to calculate MAU for (defaults to yesterday)
        
    Returns:
        int: Number of users active in the 30 days ending at target_date
        
    Example:
        >>> calculate_mau(date(2025, 12, 6))
        8456
    """
    from users.models import User
    
    if target_date is None:
        now_arg = timezone.now().astimezone(ARG_TZ)
        target_date = (now_arg - timedelta(days=1)).date()
    
    # Convert date to datetime range in Argentina time
    # MAU: End of today back 30 days
    naive_end = datetime.combine(target_date, datetime.max.time())
    end_time_arg = _localize_arg(naive_end)
    end_time = end_time_arg.astimezone(UTC_TZ)
    
    # Start: 29 days ago start of day (total 30 days including today)
    start_date = target_date - timedelta(days=29)
    naive_start = datetime.combine(start_date, datetime.min.time())
    start_time_arg = _localize_arg(naive_start)
    start_time = start_time_arg.astimezone(UTC_TZ)
    
    mau = _users().filter(
        onboarded_at__isnull=False,
        last_activity_at__gte=start_time,
        last_activity_at__lte=end_time
    ).count()
    
    logger.debug(f"MAU for {target_date}: {mau}")
    return mau


def calculate_country_metrics(target_date=None):
    """
    Calculate DAU/WAU/MAU broken down by country
    
    Args:
        target_date: Date to calculate metrics for (defaults to yesterday)
        
    Returns:
        dict: Country code -> metrics dict
        
    Example:
        >>> calculate_country_metrics(date(2025, 12, 6))
        {
            'VE': {'dau': 1500, 'wau': 2800, 'mau': 4200, 'total_users': 5000},
            'AR': {'dau': 800, 'wau': 1500, 'mau': 2300, 'total_users': 3000},
            ...
        }
    """
    from users.models import User
    if target_date is None:
        target_date = (timezone.now() - timedelta(days=1)).date()
    
    # Convert date to datetime range in Argentina time
    naive_end = datetime.combine(target_date, datetime.max.time())
    end_time_arg = _localize_arg(naive_end)
    end_time = end_time_arg.astimezone(UTC_TZ)
    
    # DAU: Today
    naive_start_dau = datetime.combine(target_date, datetime.min.time())
    start_arg_dau = _localize_arg(naive_start_dau)
    dau_start = start_arg_dau.astimezone(UTC_TZ)

    # WAU: Last 7 days
    start_date_wau = target_date - timedelta(days=6)
    naive_start_wau = datetime.combine(start_date_wau, datetime.min.time())
    start_arg_wau = _localize_arg(naive_start_wau)
    wau_start = start_arg_wau.astimezone(UTC_TZ)

    # MAU: Last 30 days
    start_date_mau = target_date - timedelta(days=29)
    naive_start_mau = datetime.combine(start_date_mau, datetime.min.time())
    start_arg_mau = _localize_arg(naive_start_mau)
    mau_start = start_arg_mau.astimezone(UTC_TZ)
    
    # Get all countries with users
    countries = get_real_users_queryset().filter(
        country__isnull=False
    ).values_list('country', flat=True).distinct()
    
    metrics = {}
    
    for country_code in countries:
        if not country_code:
            continue
            
        country_users = get_real_users_queryset().filter(country=country_code)
        
        # Calculate DAU for this country
        dau = country_users.filter(
            last_activity_at__gte=dau_start,
            last_activity_at__lte=end_time
        ).count()
        
        # Calculate WAU for this country
        wau = country_users.filter(
            last_activity_at__gte=wau_start,
            last_activity_at__lte=end_time
        ).count()
        
        # Calculate MAU for this country
        mau = country_users.filter(
            last_activity_at__gte=mau_start,
            last_activity_at__lte=end_time
        ).count()
        
        # Total users from this country as of the target date (finished
        # signup by then), like the global total.
        total_users = country_users.filter(onboarded_at__lte=end_time).count()
        
        # New users today from this country
        new_users_today = country_users.filter(
            onboarded_at__gte=dau_start,
            onboarded_at__lte=end_time
        ).count()
        
        metrics[country_code] = {
            'dau': dau,
            'wau': wau,
            'mau': mau,
            'total_users': total_users,
            'new_users_today': new_users_today,
        }
        
        logger.debug(f"Country {country_code} metrics for {target_date}: {metrics[country_code]}")
    
    return metrics


def snapshot_daily_metrics(target_date=None):
    """
    Create a daily metrics snapshot for a specific date
    
    This function calculates and stores DAU/WAU/MAU metrics for the target date.
    It's idempotent - if a snapshot already exists for the date, it will be updated.
    
    Args:
        target_date: Date to snapshot (defaults to yesterday)
        
    Returns:
        DailyMetrics: The created or updated snapshot
        
    Example:
        >>> snapshot = snapshot_daily_metrics(date(2025, 12, 6))
        >>> print(f"DAU: {snapshot.dau}, MAU: {snapshot.mau}")
    """
    from users.models import User
    from users.models_analytics import DailyMetrics
    
    if target_date is None:
        now_arg = timezone.now().astimezone(ARG_TZ)
        target_date = (now_arg - timedelta(days=1)).date()
    
    logger.info(f"Creating daily metrics snapshot for {target_date} (Argentina Time)")
    
    # Calculate metrics
    dau = calculate_dau(target_date)
    wau = calculate_wau(target_date)
    mau = calculate_mau(target_date)
    
    # Calculate total users as of target date (Real Users only)
    # end_time is end of target_date in Argentina, converted to UTC
    # end_time is end of target_date in Argentina, converted to UTC
    naive_end = datetime.combine(target_date, datetime.max.time())
    end_time_arg = _localize_arg(naive_end)
    end_time = end_time_arg.astimezone(UTC_TZ)
    
    # Dated by onboarded_at (finished signup), like new users below: a past
    # day's total never grows when an old account finishes signup later.
    total_users = _users().filter(onboarded_at__lte=end_time).count()
    
    # Calculate new users on target date
    # start_time is start of target_date in Argentina
    naive_start = datetime.combine(target_date, datetime.min.time())
    start_time_arg = _localize_arg(naive_start)
    start_time = start_time_arg.astimezone(UTC_TZ)
    new_users_today = _users().filter(
        onboarded_at__gte=start_time,
        onboarded_at__lte=end_time
    ).count()
    
    # Calculate DAU/MAU ratio
    dau_mau_ratio = Decimal(dau) / Decimal(mau) if mau > 0 else Decimal('0')
    
    # Create or update snapshot
    snapshot, created = DailyMetrics.objects.update_or_create(
        date=target_date,
        defaults={
            'dau': dau,
            'wau': wau,
            'mau': mau,
            'total_users': total_users,
            'new_users_today': new_users_today,
            'dau_mau_ratio': dau_mau_ratio,
        }
    )
    
    action = "Created" if created else "Updated"
    logger.info(f"{action} daily metrics snapshot for {target_date}: DAU={dau}, WAU={wau}, MAU={mau}")
    
    return snapshot


def snapshot_country_metrics(target_date=None):
    """
    Create country-specific metrics snapshots for a specific date
    
    Args:
        target_date: Date to snapshot (defaults to yesterday)
        
    Returns:
        list: List of created/updated CountryMetrics objects
        
    Example:
        >>> snapshots = snapshot_country_metrics(date(2025, 12, 6))
        >>> print(f"Captured metrics for {len(snapshots)} countries")
    """
    from users.models_analytics import CountryMetrics
    
    if target_date is None:
        target_date = (timezone.now() - timedelta(days=1)).date()
    
    logger.info(f"Creating country metrics snapshots for {target_date}")
    
    # Calculate metrics for all countries
    country_data = calculate_country_metrics(target_date)
    
    snapshots = []
    for country_code, metrics in country_data.items():
        snapshot, created = CountryMetrics.objects.update_or_create(
            date=target_date,
            country_code=country_code,
            defaults={
                'dau': metrics['dau'],
                'wau': metrics['wau'],
                'mau': metrics['mau'],
                'total_users': metrics['total_users'],
                'new_users_today': metrics['new_users_today'],
            }
        )
        snapshots.append(snapshot)
        
        action = "Created" if created else "Updated"
        logger.debug(f"{action} country metrics for {country_code} on {target_date}")
    
    logger.info(f"Captured metrics for {len(snapshots)} countries on {target_date}")
    return snapshots


def get_growth_rate(metric='mau', days_back=7, target_date=None):
    """
    Calculate growth rate for a specific metric
    
    Args:
        metric: Metric to calculate growth for ('dau', 'wau', or 'mau')
        days_back: Number of days to look back for comparison
        target_date: Date to calculate from (defaults to yesterday)
        
    Returns:
        Decimal: Growth rate as percentage (e.g., 15.5 for 15.5% growth)
        None if insufficient data
        
    Example:
        >>> growth = get_growth_rate('mau', days_back=7)
        >>> print(f"MAU grew {growth}% this week")
    """
    from users.models_analytics import DailyMetrics
    
    if target_date is None:
        target_date = (timezone.now() - timedelta(days=1)).date()
    
    comparison_date = target_date - timedelta(days=days_back)
    
    try:
        current = DailyMetrics.objects.get(date=target_date)
        previous = DailyMetrics.objects.get(date=comparison_date)
        
        current_value = getattr(current, metric)
        previous_value = getattr(previous, metric)
        
        if previous_value == 0:
            return None
        
        growth = ((current_value - previous_value) / previous_value) * 100
        return Decimal(str(growth)).quantize(Decimal('0.01'))
        
    except DailyMetrics.DoesNotExist:
        logger.warning(f"Missing metrics for growth calculation: {target_date} or {comparison_date}")
        return None


def get_dau_mau_ratio(target_date=None):
    """
    Calculate DAU/MAU ratio for a specific date
    
    Args:
        target_date: Date to calculate ratio for (defaults to yesterday)
        
    Returns:
        Decimal: DAU/MAU ratio (0.0 to 1.0)
        
    Example:
        >>> ratio = get_dau_mau_ratio()
        >>> print(f"Engagement ratio: {ratio:.2%}")
    """
    from users.models_analytics import DailyMetrics
    
    if target_date is None:
        target_date = (timezone.now() - timedelta(days=1)).date()
    
    try:
        snapshot = DailyMetrics.objects.get(date=target_date)
        return snapshot.dau_mau_ratio
    except DailyMetrics.DoesNotExist:
        # Calculate on the fly if no snapshot exists
        dau = calculate_dau(target_date)
        mau = calculate_mau(target_date)
        return Decimal(dau) / Decimal(mau) if mau > 0 else Decimal('0')


def funnel_audience():
    """Keep anonymous traffic and the separate managed share row for campaign reporting."""
    from users.models import TrackedReferralAccount
    campaigns = TrackedReferralAccount.objects.filter(user__is_platform_test_account=False,
        cohort__in=('official_confio4world', 'official_confio4brasil', 'creator_julianmoonluna')).values('user_id')
    return (Q(user__isnull=True) | Q(user__in=_users()) |
            Q(event_name='referral_whatsapp_share_tapped', user_id__in=campaigns))
