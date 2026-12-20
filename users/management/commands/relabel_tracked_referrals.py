"""Re-label the referral funnel with the tracked referral accounts (founder,
UGC creators, official accounts; users.TrackedReferralAccount).

Run once after deploying a change to how funnel events are classified:

    myvenv/bin/python manage.py relabel_tracked_referrals --all-days

With --all-days it re-derives the label of every referral by today's rules
alone (all of them, soft-deleted ones included: tens of thousands of rows,
only changed ones written; a label an earlier rule gave is not kept, nor is a
renamed account's name-matched label — run it after a change to the rules,
not as routine) and rebuilds the referral-funnel rollup of every day in the last 90
the nightly rollup has already done (never today, nor the partly pruned day
at the cutoff). Without it, only the tracked accounts' referrals and days.
"""
from django.core.management.base import BaseCommand

from users.tasks import relabel_tracked_referral_history


class Command(BaseCommand):
    help = "Re-label tracked referral accounts' referrals and rebuild the funnel rollups."

    def add_arguments(self, parser):
        parser.add_argument('--account-id', type=int, action='append', dest='account_ids',
                            help='Only this TrackedReferralAccount (repeatable); default all.')
        parser.add_argument('--all-days', action='store_true',
                            help="Re-derive every referral (soft-deleted ones too) and rebuild every whole day in the "
                                 "window, not only the accounts' referrals and days.")

    def handle(self, *args, account_ids=None, all_days=False, **options):
        from django.core.management.base import CommandError

        from users.models_analytics import TrackedReferralAccount

        if account_ids:
            missing = set(account_ids) - set(
                TrackedReferralAccount.objects.filter(pk__in=account_ids).values_list('pk', flat=True))
            if missing:
                raise CommandError(f'No tracked referral account with id {sorted(missing)}.')
            from users.funnel import BUILTIN_COHORTS

            for account in TrackedReferralAccount.objects.filter(pk__in=account_ids):
                if not account.cohort or account.cohort in BUILTIN_COHORTS:
                    self.stderr.write(f'Skipping account {account.pk}: its label {account.cohort!r} is empty or '
                                      'built-in, so the funnel ignores it.')
        from users.tasks import TRANSIENT_DB_ERRORS

        # Run here, a transient database error isn't retried by celery: the
        # run is idempotent, so try it again here, as the task would.
        attempts = 4  # the task's first run plus its max_retries=3
        for attempt in range(attempts):
            try:
                result = relabel_tracked_referral_history.run(account_ids, all_days)
                break
            except TRANSIENT_DB_ERRORS as e:
                if attempt == attempts - 1:
                    raise CommandError(f'A database error stopped all {attempts} runs ({e}): re-run this command.')
                self.stderr.write(f'Database error ({e}); running again.')
                from django.db import close_old_connections

                close_old_connections()
        self.stdout.write(str(result))
