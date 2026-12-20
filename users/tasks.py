"""
Celery tasks for user achievements and scheduled checks
"""
from celery import shared_task
from django.utils import timezone
from datetime import datetime, time as dt_time, timedelta, timezone as dt_timezone
from django.core.management import call_command
import logging
from functools import wraps
from django.db import InterfaceError, OperationalError, connection
from django.db import transaction
from django.db.models import Q


def _reenrollment_cohort():
    return Q(is_keyless_migrated=False) | Q(bsc_address__isnull=True) | Q(bsc_address='')

logger = logging.getLogger(__name__)

# Errors worth a retry (a lost connection, a lock timeout); others fail the same way again.
TRANSIENT_DB_ERRORS = (OperationalError, InterfaceError)


def ensure_db_connection_closed(func):
    """Decorator to ensure database connections are properly closed after task execution"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            result = func(*args, **kwargs)
            return result
        finally:
            connection.close()
    return wrapper


@shared_task(name='users.assess_wallet_reenrollment_account')
@ensure_db_connection_closed
def assess_wallet_reenrollment_account(account_id, lease=None):
    """Compute the expensive complete-history proof away from authentication."""
    from users.models import Account
    from users.web3auth_schema import (
        _inspect_wallet_reenrollment,
        _acquire_wallet_reenrollment_assessment_lease,
        _release_wallet_reenrollment_assessment_lease,
        _store_wallet_reenrollment_assessment,
        _wallet_reenrollment_assessment,
        _wallet_reenrollment_candidate,
    )

    if lease:
        owns_lease = Account.objects.filter(
            pk=account_id,
            wallet_reenrollment_assessment_lease=lease,
        ).exists()
        if not owns_lease:
            return 'lease_lost'
    else:
        lease = _acquire_wallet_reenrollment_assessment_lease(account_id)
    if not lease:
        return 'already_running'
    try:
        account = Account.objects.filter(
            _reenrollment_cohort(),
            id=account_id,
            account_type='personal',
            account_index=0,
            algorand_address__isnull=False,
            deleted_at__isnull=True,
        ).first()
        if not account:
            return 'not_candidate'
        if _wallet_reenrollment_assessment(account):
            return 'already_assessed'

        old_algorand = account.algorand_address
        old_bsc = account.bsc_address or ''
        inspection = _inspect_wallet_reenrollment(account)

        with transaction.atomic():
            locked = Account.objects.select_for_update().filter(pk=account.pk).first()
            if (
                not locked
                or not _wallet_reenrollment_candidate(locked)
                or locked.algorand_address != old_algorand
                or (locked.bsc_address or '').lower() != old_bsc.lower()
                or locked.wallet_reenrollment_assessment_lease != lease
            ):
                return 'lease_or_account_changed'
            assessment = _store_wallet_reenrollment_assessment(locked, inspection)
        return assessment.get('status')
    finally:
        _release_wallet_reenrollment_assessment_lease(account_id, lease)


@shared_task(name='users.queue_wallet_reenrollment_assessments')
@ensure_db_connection_closed
def queue_wallet_reenrollment_assessments(batch_size=25):
    """Continuously warm the finite legacy cohort before clients need it."""
    from users.models import Account
    from users.web3auth_schema import (
        _acquire_wallet_reenrollment_assessment_lease,
        _wallet_reenrollment_assessment,
    )

    batch_size = max(0, int(batch_size))
    if batch_size == 0:
        return 0
    retry_before = timezone.now() - timedelta(minutes=5)
    candidates = Account.objects.filter(
        _reenrollment_cohort(),
        account_type='personal',
        account_index=0,
        algorand_address__isnull=False,
        deleted_at__isnull=True,
    ).only(
        'id',
        'algorand_address',
        'bsc_address',
        'wallet_reenrollment_assessment',
        'wallet_reenrollment_assessed_at',
    ).order_by('id')

    # Use the same version + anchor validation as login. A raw terminal JSON
    # status is not enough: the Algorand/BSC anchor may have changed since the
    # assessment was written, in which case login will (correctly) reject it.
    account_ids = []
    for account in candidates.iterator(chunk_size=200):
        if _wallet_reenrollment_assessment(account):
            continue
        value = account.wallet_reenrollment_assessment or {}
        if (
            value.get('status') == 'retry'
            and account.wallet_reenrollment_assessed_at
            and account.wallet_reenrollment_assessed_at > retry_before
        ):
            continue
        account_ids.append(account.id)
        if len(account_ids) >= batch_size:
            break
    queued = 0
    for account_id in account_ids:
        lease = _acquire_wallet_reenrollment_assessment_lease(account_id)
        if not lease:
            continue
        try:
            assess_wallet_reenrollment_account.delay(account_id, lease)
            queued += 1
        except Exception:
            from users.web3auth_schema import _release_wallet_reenrollment_assessment_lease
            _release_wallet_reenrollment_assessment_lease(account_id, lease)
            raise
    return queued


@shared_task(name='users.check_hodler_achievements')
@ensure_db_connection_closed
def check_hodler_achievements():
    """
    Daily task to check and award Hodler achievements
    
    This task should be scheduled to run daily at midnight UTC:
    
    In your celery beat schedule:
    
    CELERY_BEAT_SCHEDULE = {
        'check-hodler-achievements': {
            'task': 'users.check_hodler_achievements',
            'schedule': crontab(hour=0, minute=0),  # Run at midnight UTC
        },
    }
    """
    try:
        logger.info("Starting Hodler achievement check...")
        call_command('check_hodler_achievements')
        logger.info("Hodler achievement check completed successfully")
        return "Success"
    except Exception as e:
        logger.error(f"Error in Hodler achievement check: {str(e)}")
        raise


@shared_task(name='users.arm_dormant_rating_prompts')
@ensure_db_connection_closed
def arm_dormant_rating_prompts():
    """Fallback path: arm rating_prompt_due_at for users who captured ICP but
    never returned for a second cUSD activity within 14 days.

    The signal-armed path (post_save handlers on Conversion / SendTransaction)
    handles active users; this beat catches the one-and-done cohort so we still
    surface a Rating modal on their next app open.
    """
    from users.models import User

    cutoff = timezone.now() - timedelta(days=14)
    armed = User.objects.filter(
        confio_icp_captured_at__isnull=False,
        confio_icp_captured_at__lte=cutoff,
        rating_prompt_due_at__isnull=True,
        confio_rating_prompted_at__isnull=True,
        deleted_at__isnull=True,
    ).update(rating_prompt_due_at=timezone.now())
    logger.info("arm_dormant_rating_prompts armed %d users", armed)
    return armed


@shared_task(name='users.cleanup_expired_referrals')
@ensure_db_connection_closed
def cleanup_expired_referrals():
    """
    Clean up expired referral windows (users who didn't complete first transaction)
    
    This task should run weekly to update referral statuses:
    
    CELERY_BEAT_SCHEDULE = {
        'cleanup-expired-referrals': {
            'task': 'users.cleanup_expired_referrals',
            'schedule': crontab(hour=1, minute=0, day_of_week=1),  # Monday 1 AM UTC
        },
    }
    """
    from users.models import InfluencerReferral
    
    try:
        # Find referrals that are still pending after 30 days
        cutoff_date = timezone.now() - timedelta(days=30)
        
        expired_referrals = InfluencerReferral.objects.filter(
            status='pending',
            created_at__lte=cutoff_date
        )
        
        count = expired_referrals.count()
        
        # Update to expired status
        expired_referrals.update(status='expired')
        
        logger.info(f"Marked {count} referrals as expired")
        return f"Expired {count} referrals"
        
    except Exception as e:
        logger.error(f"Error cleaning up expired referrals: {str(e)}")
        raise


@shared_task(name='users.achievement_stats_report')
@ensure_db_connection_closed
def achievement_stats_report():
    """
    Generate weekly achievement statistics report
    
    CELERY_BEAT_SCHEDULE = {
        'achievement-stats-report': {
            'task': 'users.achievement_stats_report',
            'schedule': crontab(hour=9, minute=0, day_of_week=1),  # Monday 9 AM UTC
        },
    }
    """
    from users.models import AchievementType, UserAchievement
    from django.db.models import Count, Q
    
    try:
        stats = {}
        
        # Get stats for each active achievement
        for achievement in AchievementType.objects.filter(is_active=True):
            earned_count = UserAchievement.objects.filter(
                achievement_type=achievement,
                status='earned'
            ).count()
            
            claimed_count = UserAchievement.objects.filter(
                achievement_type=achievement,
                status='claimed'
            ).count()
            
            stats[achievement.slug] = {
                'name': achievement.name,
                'total_earned': earned_count,
                'total_claimed': claimed_count,
                'unclaimed': earned_count,
                'confio_reward': float(achievement.confio_reward),
                'total_confio_distributed': float(achievement.confio_reward * claimed_count)
            }
        
        # Special check for Pionero Beta limit
        pionero_count = UserAchievement.objects.filter(
            achievement_type__slug='pionero_beta'
        ).count()
        
        stats['pionero_beta']['remaining_slots'] = max(0, 10000 - pionero_count)
        
        logger.info(f"Achievement stats generated: {stats}")
        return stats
        
    except Exception as e:
        logger.error(f"Error generating achievement stats: {str(e)}")
        raise


@shared_task(name='users.capture_daily_metrics')
@ensure_db_connection_closed
def capture_daily_metrics():
    """
    Capture daily DAU/WAU/MAU metrics snapshot
    
    This task should be scheduled to run daily at 3:00 AM UTC:
    
    CELERY_BEAT_SCHEDULE = {
        'capture-daily-metrics': {
            'task': 'users.capture_daily_metrics',
            'schedule': crontab(hour=3, minute=0),  # Daily at 3:00 AM UTC
        },
    }
    
    The task captures metrics for yesterday (the most recently completed day).
    """
    from users.analytics import snapshot_daily_metrics
    from datetime import timedelta
    
    try:
        # Capture metrics for yesterday (most recently completed day)
        target_date = (timezone.now() - timedelta(days=1)).date()
        
        logger.info(f"Starting daily metrics capture for {target_date}")
        snapshot = snapshot_daily_metrics(target_date)
        
        logger.info(
            f"Successfully captured daily metrics for {target_date}: "
            f"DAU={snapshot.dau:,}, WAU={snapshot.wau:,}, MAU={snapshot.mau:,}, "
            f"Total Users={snapshot.total_users:,}, New Users={snapshot.new_users_today:,}"
        )
        
        return {
            'date': str(target_date),
            'dau': snapshot.dau,
            'wau': snapshot.wau,
            'mau': snapshot.mau,
            'total_users': snapshot.total_users,
            'new_users_today': snapshot.new_users_today,
        }
        
    except Exception as e:
        logger.error(f"Error capturing daily metrics: {str(e)}", exc_info=True)
        raise


@shared_task(name='users.capture_country_metrics')
@ensure_db_connection_closed
def capture_country_metrics():
    """
    Capture country-specific DAU/WAU/MAU metrics snapshots
    
    This task should be scheduled to run daily at 3:15 AM UTC:
    
    CELERY_BEAT_SCHEDULE = {
        'capture-country-metrics': {
            'task': 'users.capture_country_metrics',
            'schedule': crontab(hour=3, minute=15),  # Daily at 3:15 AM UTC
        },
    }
    
    The task captures metrics for yesterday (the most recently completed day).
    """
    from users.analytics import snapshot_country_metrics
    from datetime import timedelta
    
    try:
        # Capture metrics for yesterday (most recently completed day)
        target_date = (timezone.now() - timedelta(days=1)).date()
        
        logger.info(f"Starting country metrics capture for {target_date}")
        snapshots = snapshot_country_metrics(target_date)
        
        # Log summary
        country_summary = {}
        for snapshot in snapshots:
            country_summary[snapshot.country_code] = {
                'dau': snapshot.dau,
                'mau': snapshot.mau,
            }
        
        logger.info(
            f"Successfully captured country metrics for {target_date}: "
            f"{len(snapshots)} countries tracked"
        )
        
        return {
            'date': str(target_date),
            'countries_tracked': len(snapshots),
            'summary': country_summary,
        }
        
    except Exception as e:
        logger.error(f"Error capturing country metrics: {str(e)}", exc_info=True)
        raise


def _utc_day(day):
    """created_at bounds of a UTC calendar day: rollup days are UTC days
    whatever timezone is active."""
    start = datetime.combine(day, dt_time.min, tzinfo=dt_timezone.utc)
    return {'created_at__gte': start, 'created_at__lt': start + timedelta(days=1)}


def rebuild_funnel_rollup_day(target_date, source_type=None, exclude_source_type=None):
    """Rebuild one day's FunnelDailyRollup rows from its raw FunnelEvent rows
    (only those of source_type when given: a referral relabel leaves the
    day's other funnels as they were rolled up; exclude_source_type leaves
    that one as it was). A whole-day rebuild whose referral rows can't be
    classified (the tracked list unreadable) still rolls up the other funnels,
    then raises.

    Atomic, and one rebuild per date at a time (the nightly rollup and a
    tracked-account relabel can hit the same day), so readers never see a
    half-written day. Returns the number of segments written.
    """
    if source_type is None and exclude_source_type is None:
        try:
            return _rebuild_funnel_rollup_day(target_date)
        except Exception:
            try:
                _rebuild_funnel_rollup_day(target_date, exclude_source_type='referral_link')
            except Exception:
                logger.exception('funnel rollup of %s failed for the other funnels too', target_date)
            raise
    return _rebuild_funnel_rollup_day(target_date, source_type, exclude_source_type)


def _rebuild_funnel_rollup_day(target_date, source_type=None, exclude_source_type=None):
    """See rebuild_funnel_rollup_day."""
    from users.funnel import classify_funnel_events, clear_tracked_referral_cache
    from users.models_analytics import FunnelDailyRollup, FunnelEvent

    # Classify with the list as it is now, not this process's copy from up to
    # a minute ago (a relabel queued meanwhile would skip a day not rolled yet).
    clear_tracked_referral_cache(reset_reports=False)
    with transaction.atomic():
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'funnel_rollup:{target_date}'])
        events = FunnelEvent.objects.filter(**_utc_day(target_date))
        rollups = FunnelDailyRollup.objects.filter(date=target_date)
        if source_type is not None:
            events = events.filter(source_type=source_type)
            rollups = rollups.filter(source_type=source_type)
        if exclude_source_type is not None:
            events = events.exclude(source_type=exclude_source_type)
            rollups = rollups.exclude(source_type=exclude_source_type)
        rows = list(
            events
            # Google Play pre-launch robots are not users (security/platform_test_accounts.py).
            .exclude(user__is_platform_test_account=True)
            .values('event_name', 'country', 'platform', 'source_type', 'channel',
                    'properties', 'user_id', 'session_id', 'created_at')
        )
        grouped = {}
        for event, cohort in zip(rows, classify_funnel_events(rows)):
            key = (
                event.get('event_name') or '',
                event.get('country') or '',
                event.get('platform') or '',
                event.get('source_type') or '',
                event.get('channel') or '',
                cohort,
            )
            bucket = grouped.setdefault(key, {'count': 0, 'unique_users': set(), 'unique_sessions': set()})
            bucket['count'] += 1
            if event.get('user_id'):
                bucket['unique_users'].add(event['user_id'])
            if event.get('session_id'):
                bucket['unique_sessions'].add(event['session_id'])

        rollups.delete()
        FunnelDailyRollup.objects.bulk_create([
            FunnelDailyRollup(
                date=target_date,
                event_name=event_name,
                country=country,
                platform=platform,
                source_type=source_type,
                channel=channel,
                cohort=cohort,
                count=row['count'],
                unique_users=len(row['unique_users']),
                unique_sessions=len(row['unique_sessions']),
            )
            for (event_name, country, platform, source_type, channel, cohort), row in grouped.items()
        ])
    return len(grouped)


@shared_task(bind=True, name='users.rollup_funnel_events', max_retries=3, default_retry_delay=300)
@ensure_db_connection_closed
def rollup_funnel_events(self, target_date_str=None, nightly=None):
    """
    Roll up yesterday's UTC day of raw FunnelEvent rows into
    FunnelDailyRollup (or target_date_str), delete raw rows older than 90
    days (even when the rollup fails; a day's rows of a funnel never rolled
    up are kept up to 180 days: _prune_rolled_up_raw_events), and give a cohort to referrals left
    unclassified. A transient database error (lost connection, lock timeout) is retried in 5 minutes, up to 3 times,
    for the day resolved on the first run, as the nightly run (so a retry
    still prunes and classifies on an empty day).
    """
    from assistant.guide import prune_guide_events
    from users.models_analytics import FunnelEvent

    if nightly is None:
        nightly = not target_date_str
    try:
        target_date = (
            datetime.strptime(target_date_str, '%Y-%m-%d').date()
            if target_date_str
            else (timezone.now() - timedelta(days=1)).astimezone(dt_timezone.utc).date()
        )
        retention_cutoff = timezone.now() - timedelta(days=90)

        logger.info("Starting funnel rollup for %s", target_date)

        day_events = FunnelEvent.objects.filter(**_utc_day(target_date)).exclude(user__is_platform_test_account=True)
        if not nightly and not day_events.exists():
            logger.info("Skipping funnel rollup for %s: no raw events to rebuild", target_date)
            return {
                'date': str(target_date),
                'segments': 0,
                'deleted_raw': 0,
                'skipped': True,
            }

        try:
            rollup_count = _rebuild_day_keeping_pruned_funnels(target_date, retention_cutoff)
        except Exception:
            # Raw rows past 90 days go even when the day's rollup fails (of
            # days already rolled up); the rollup's own error is the one raised.
            try:
                _prune_rolled_up_raw_events(retention_cutoff)
                prune_guide_events(retention_cutoff)
            except Exception:
                logger.exception('funnel prune failed too')
            raise
        deleted_raw = _prune_rolled_up_raw_events(retention_cutoff)
        deleted_guide = prune_guide_events(retention_cutoff)
        try:
            relabel_unclassified_referrals()
        except Exception:
            logger.exception('could not classify referrals without a cohort')

        logger.info(
            "Funnel rollup complete for %s: segments=%s deleted_raw=%s deleted_guide=%s",
            target_date,
            rollup_count,
            deleted_raw,
            deleted_guide,
        )
        return {
            'date': str(target_date),
            'segments': rollup_count,
            'deleted_raw': deleted_raw,
        }
    except TRANSIENT_DB_ERRORS as e:
        logger.error("Error rolling up funnel events: %s", str(e), exc_info=True)
        # Retried in 5 minutes, up to 3 times, for the day resolved now: a
        # retry past UTC midnight must not roll up the next day instead.
        raise self.retry(exc=e, args=[], kwargs={'target_date_str': target_date.isoformat(),
                                                 'nightly': bool(nightly)}, countdown=300)
    except Exception as e:
        logger.error("Error rolling up funnel events: %s", str(e), exc_info=True)
        raise



@shared_task(name='users.refresh_residence_countries')
@ensure_db_connection_closed
def refresh_residence_countries(batch_size=500):
    """Daily: move each user seen in the last day to their 90-day residence
    country, device location first, then IP majority (users.residence). Users with no new activity keep what they have;
    the refresh never writes null."""
    from security.models import IPDeviceUser
    from users.residence import refresh_residence_country
    from django.contrib.auth import get_user_model

    User = get_user_model()
    since = timezone.now() - timedelta(days=1)
    from security.models import LocationReading
    user_ids = (IPDeviceUser.objects.filter(last_seen__gte=since)
                .values_list('user_id', flat=True).distinct())
    # A device location sent in the last day counts as being seen too.
    located_ids = (LocationReading.objects.filter(created_at__gte=since)
                   .values_list('user_id', flat=True).distinct())
    moved = checked = 0
    # Review-link accounts too, active or not: an ended grant must hand the
    # account its country back even if the reviewer never returns.
    candidates = User.objects.filter(
        Q(id__in=user_ids) | Q(id__in=located_ids) | Q(country_source=User.COUNTRY_SOURCE_REVIEW), is_active=True)
    for user in candidates.iterator(chunk_size=batch_size):
        checked += 1
        try:
            moved += int(refresh_residence_country(user))
        except Exception:  # noqa: BLE001 — one user must not stop the batch
            logger.exception('[RESIDENCE] refresh failed user_id=%s', user.id)
    logger.info('Residence refresh: checked=%s moved=%s', checked, moved)
    return {'checked': checked, 'moved': moved}


@shared_task(name='users.refresh_direct_receive_flags')
@ensure_db_connection_closed
def refresh_direct_receive_flags():
    """Daily: nudge or block direct personal receiving by distinct payers
    (users/direct_receive.py)."""
    from users.direct_receive import refresh_flags
    result = refresh_flags()
    logger.info('Direct-receive flags: %s', result)
    return result


@shared_task(name='users.backfill_phone_onboarded')
@ensure_db_connection_closed
def backfill_phone_onboarded():
    """Hourly: a phone linked by a worker still running pre-onboarded_at code
    (the deploy window), or by any path that skipped phone_linking, still
    ends signup. Same rule as migration 0058, dated now. Idempotent."""
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return User.objects.filter(onboarded_at__isnull=True, phone_number__isnull=False).exclude(
        phone_number='').update(onboarded_at=timezone.now())


@shared_task(name='users.sync_referral_conversions')
@ensure_db_connection_closed
def sync_referral_conversions_task():
    """Referral status follows funding (achievements/referral_conversion.py)."""
    from achievements.referral_conversion import sync_referral_conversions
    return sync_referral_conversions()


def relabel_unclassified_referrals(accounts=None):
    """Give a cohort to referrals saved while the tracked-account list
    couldn't be read (they were left with ''). Returns how many changed."""
    from achievements.models import UserReferral
    from users.funnel import tracked_referral_accounts

    accounts = tracked_referral_accounts() if accounts is None else accounts
    changed = []
    fields = ('id', 'referrer_user_id', 'referrer_identifier', 'attribution_data', 'cohort', 'created_at')
    for referral in UserReferral.all_objects.filter(cohort='').only(*fields).iterator():  # soft-deleted too
        try:
            cohort = referral._derive_cohort(accounts)
        except Exception:  # one bad legacy row must not stop the rest
            logger.exception('Could not derive the cohort of referral %s', referral.pk)
            continue
        if cohort:
            changed.append((referral, cohort))
    return _write_cohorts(changed)


def _write_cohorts(changed):
    """Store re-derived labels, each only if the referral still holds what
    it was derived from (referrer, identifier, attribution data, old label):
    a save that changed it meanwhile derived its own label, which stays.
    Returns how many were written."""
    from django.db.models import Q

    from achievements.models import UserReferral

    written = 0
    for referral, cohort in changed:
        same = UserReferral.all_objects.filter(  # soft-deleted ones too
            pk=referral.pk, cohort=referral.cohort, referrer_user_id=referral.referrer_user_id,
            referrer_identifier=referral.referrer_identifier)
        if referral.attribution_data is None:  # SQL NULL or JSON null
            same = same.filter(Q(attribution_data__isnull=True) | Q(attribution_data=None))
        else:
            same = same.filter(attribution_data=referral.attribution_data)
        written += same.update(cohort=cohort)
    return written


def _rebuild_day_keeping_pruned_funnels(target_date, retention_cutoff):
    """Rebuild a day's rollup. A day at or past the 90-day cutoff (a re-run of
    one the prune kept) only gets the funnels it has counted raw rows of and no
    rollup for: the others' raw rows are pruned, so rebuilding them from what's
    left would lose their counts for good."""
    from users.models_analytics import FunnelDailyRollup, FunnelEvent

    if target_date > retention_cutoff.astimezone(dt_timezone.utc).date():
        return rebuild_funnel_rollup_day(target_date)
    raw = set(FunnelEvent.objects.filter(**_utc_day(target_date)).exclude(user__is_platform_test_account=True)
              .order_by().values_list('source_type', flat=True).distinct())
    rolled = set(FunnelDailyRollup.objects.filter(date=target_date).order_by()
                 .values_list('source_type', flat=True).distinct())
    written, first_error = 0, None
    for source_type in sorted(raw - rolled, key=str):  # one failing funnel doesn't stop the others
        try:
            written += rebuild_funnel_rollup_day(target_date, source_type=source_type)
        except Exception as e:
            logger.exception('funnel rollup of %s failed for %s', target_date, source_type)
            first_error = first_error or e
    if first_error is not None:
        raise first_error
    return written


def _prune_rolled_up_raw_events(retention_cutoff):
    """Delete raw FunnelEvent rows older than the cutoff, but keep a UTC
    day's rows of a funnel (source_type) that the rollup would count and has
    no rollup for (a rollup failing night after night, or failing for the
    referral funnel only, must not lose them: ops can still re-run the day).
    Rows the rollup never counts (platform test accounts) don't hold a day
    back, and nothing is kept past twice the retention. Returns the count."""
    from django.db.models import Q
    from django.db.models.functions import TruncDate
    from users.models_analytics import FunnelDailyRollup, FunnelEvent

    old = FunnelEvent.objects.filter(created_at__lt=retention_cutoff)
    counted = set(
        old.exclude(user__is_platform_test_account=True)
        .annotate(utc_day=TruncDate('created_at', tzinfo=dt_timezone.utc))
        .order_by().values_list('utc_day', 'source_type').distinct()
    )
    days = {day for day, _ in counted}
    rolled = set(FunnelDailyRollup.objects.filter(date__in=days).order_by()
                 .values_list('date', 'source_type').distinct())
    hard_cutoff = (retention_cutoff - (timezone.now() - retention_cutoff)).astimezone(dt_timezone.utc).date()
    missing = sorted(pair for pair in counted - rolled if pair[0] > hard_cutoff)
    if missing:
        logger.error('Keeping raw funnel events of %s: those funnels were never rolled up that day '
                     '(re-run each day with users.tasks.rollup_funnel_events(<date>): it rebuilds only those)',
                     missing)
        keep = Q()
        for day, source_type in missing:
            keep |= Q(created_at__gte=datetime.combine(day, dt_time.min, tzinfo=dt_timezone.utc),
                      created_at__lt=datetime.combine(day + timedelta(days=1), dt_time.min, tzinfo=dt_timezone.utc),
                      source_type=source_type)
        old = old.exclude(keep)
    deleted, _ = old.delete()
    return deleted


@shared_task(bind=True, name='users.relabel_tracked_referral_history', max_retries=3, default_retry_delay=300)
@ensure_db_connection_closed
def relabel_tracked_referral_history(self, account_ids=None, all_days=False):
    """See _relabel_history. A transient database error (a read, the update, a
    day's rebuild) retries the whole run, which is idempotent, in 5 minutes,
    up to 3 times."""
    try:
        return _relabel_history(account_ids, all_days)
    except TRANSIENT_DB_ERRORS as e:
        logger.error('Re-labelling tracked referrals failed: %s', e, exc_info=True)
        raise self.retry(exc=e, args=[], kwargs={'account_ids': account_ids, 'all_days': all_days}, countdown=300)


def _relabel_history(account_ids=None, all_days=False):
    """After tracked referral accounts are added, deactivated or reactivated
    in the admin (account_ids: TrackedReferralAccount ids; None = all):
    re-derive the cohort of their UserReferral rows and rebuild the
    referral-link rollups of each day that has their raw events. all_days:
    rebuild every such day in the window instead (once after deploying a
    rule change).

    Only whole days still holding all their raw rows are rebuilt (raw rows are
    kept 90 days; older days keep the label they were rolled up with), and only
    their referral-link rows: other funnels stay as rolled up. A rebuilt day is
    derived from today's state, as any manual rollup_funnel_events(date) re-run
    is (e.g. a since-deleted user's deposit has no referral to follow any more).
    """
    from achievements.models import UserReferral
    from users.funnel import BUILTIN_COHORTS, clear_tracked_referral_cache, tracked_referral_accounts
    from users.models_analytics import FunnelDailyRollup, FunnelEvent, TrackedReferralAccount

    clear_tracked_referral_cache()
    accounts = tracked_referral_accounts()
    # A row a raw write gave a built-in label is ignored, as everywhere.
    tracked = (TrackedReferralAccount.objects.select_related('user')
               .exclude(cohort__in=BUILTIN_COHORTS).exclude(cohort=''))
    if account_ids is not None:
        tracked = tracked.filter(pk__in=account_ids)
    tracked = list(tracked)
    if not tracked and not all_days:
        return {'accounts': 0, 'referrals_relabeled': 0, 'unclassified_fixed': 0, 'days_rebuilt': 0}

    # Also rows already filed under these cohorts that no longer match them
    # (e.g. labelled by name under an earlier rule, but the referrer is known
    # and someone else).
    referral_q = (Q(referrer_user_id__in=[account.user_id for account in tracked])
                  | Q(cohort__in=[account.cohort for account in tracked]))
    code_q = Q()
    for account in tracked:
        code = account.referral_code
        if code:
            # By name only where the referrer isn't known (else by user, above),
            # as _code reads it (users.funnel.code_iregex).
            from users.funnel import code_iregex

            name = code_iregex(code)
            referral_q |= Q(referrer_user__isnull=True) & (
                Q(referrer_identifier__iregex=name)
                # No identifier: _derive_cohort falls back to the attribution code.
                | (Q(referrer_identifier__iregex=code_iregex('')) & (
                    Q(attribution_data__referral_code__iregex=name)
                    | Q(attribution_data__properties__referral_code__iregex=name))))
            code_q |= Q(properties__referral_code__iregex=name)
    if all_days:
        # The deploy run: every referral, so none keeps a label from an earlier rule.
        referrals = UserReferral.all_objects.all()  # soft-deleted ones too
    else:
        # Soft-deleted ones too, so their stored labels follow the same rules.
        referrals = UserReferral.all_objects.filter(referral_q) if tracked else UserReferral.objects.none()

    # Only the analytics label changes: no save(), so no reward-ledger signals.
    changed = []
    fields = ('id', 'referred_user_id', 'referrer_user_id', 'referrer_identifier', 'attribution_data', 'cohort',
              'created_at')
    # Their referred users (deleted referrals included: those users' rows now
    # count as unknown), read before the update below: a referral that loses
    # its tracked label must still have its user's days rebuilt. --all-days
    # rebuilds every day, so it needs none.
    referred_ids = set()
    for referral in referrals.only(*fields).iterator():
        if not all_days:
            referred_ids.add(referral.referred_user_id)
        try:
            # --all-days re-applies today's rules from scratch: a stored label
            # may come from an earlier rule (e.g. attribution code first), so
            # none is kept. Other runs keep name-matched labels of renamed accounts.
            cohort = (referral._derive_cohort_by_rules(accounts) if all_days
                      else referral._derive_cohort(accounts))
        except Exception:  # one bad legacy row must not stop the rest
            logger.exception('Could not derive the cohort of referral %s', referral.pk)
            continue
        if cohort and cohort != referral.cohort:
            changed.append((referral, cohort))
    relabeled = _write_cohorts(changed)
    unclassified_error = None
    try:
        unclassified = relabel_unclassified_referrals(accounts)
    except Exception as e:  # never stops the rebuild below; raised after it (a transient one retries the run)
        logger.exception('Re-labelling unclassified referrals failed')
        unclassified = 0
        unclassified_error = e

    # The day at the 90-day cutoff has been partly pruned: rebuilding it would
    # lose its counts for good, so only whole days after it (that one oldest
    # day can still show in the dashboard's window for a few hours each
    # night, with its old labels, until it leaves the window). Only days the
    # nightly rollup has already done (never today, nor yesterday before it
    # runs: a referral-only rollup there would hide that the day is missing).
    utc_today = timezone.now().astimezone(dt_timezone.utc).date()
    oldest_partial_day = (timezone.now() - timedelta(days=90)).astimezone(dt_timezone.utc).date()
    window = FunnelEvent.objects.filter(
        source_type='referral_link',
        created_at__gte=datetime.combine(oldest_partial_day + timedelta(days=1), dt_time.min, tzinfo=dt_timezone.utc),
        created_at__lt=datetime.combine(utc_today, dt_time.min, tzinfo=dt_timezone.utc),
    )
    if not all_days:
        # Their links' rows, their own share taps, and every row of the users they referred.
        window = window.filter(code_q | Q(user_id__in=[account.user_id for account in tracked])
                               | Q(user_id__in=referred_ids))
    rolled_up = set(FunnelDailyRollup.objects.filter(date__gt=oldest_partial_day, date__lt=utc_today)
                    .values_list('date', flat=True).distinct())
    days = sorted({moment.date() for moment in window.datetimes('created_at', 'day', tzinfo=dt_timezone.utc)}
                  & rolled_up)
    failed, other_error = [], None
    for day in days:
        try:
            rebuild_funnel_rollup_day(day, source_type='referral_link')
        except TRANSIENT_DB_ERRORS:  # the other days still go; the run is retried after
            logger.exception('Could not rebuild the referral rollups of %s', day)
            failed.append(day)
        except Exception as e:  # a bug, not a blip: the other days go, then it is raised as is
            logger.exception('Could not rebuild the referral rollups of %s', day)
            other_error = other_error or e
    # A real bug first, as is and without a retry (retrying can't fix it; the
    # transient days are rebuilt by the next run); then a transient error, retried.
    if other_error is not None:
        raise other_error
    if unclassified_error is not None and not isinstance(unclassified_error, TRANSIENT_DB_ERRORS):
        raise unclassified_error
    if failed:
        raise OperationalError(f'referral rollups not rebuilt for {failed}')
    if unclassified_error is not None:
        raise unclassified_error
    logger.info('Relabeled tracked referrals %s: referrals=%s unclassified=%s days=%s',
                [a.username for a in tracked], relabeled, unclassified, len(days))
    return {'accounts': len(tracked), 'referrals_relabeled': relabeled,
            'unclassified_fixed': unclassified, 'days_rebuilt': len(days)}
