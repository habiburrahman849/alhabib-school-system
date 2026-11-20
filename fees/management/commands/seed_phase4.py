from django.core.management.base import BaseCommand

from fees.services import seed_phase4


class Command(BaseCommand):
    help = 'Create the standard fee heads, expense categories, and an inactive demo bank account.'

    def add_arguments(self, parser):
        parser.add_argument('--defaults-only', action='store_true', help='Skip the sample bank account.')

    def handle(self, *args, **options):
        seed_phase4(include_demo=not options['defaults_only'])
        self.stdout.write(self.style.SUCCESS('Phase 4 defaults are ready.'))
