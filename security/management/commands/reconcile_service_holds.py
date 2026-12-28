from django.core.management.base import BaseCommand
from security.service_holds import audit, reconcile, review_matches


class Command(BaseCommand):
    help = 'Report permanent ban service drift. Apply only with --apply.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        self.stdout.write('Before '+str(audit()))
        self.stdout.write('Review only '+str(review_matches()))
        if options['apply']:
            self.stdout.write('Applied '+str(reconcile()))
            self.stdout.write('After '+str(audit()))
