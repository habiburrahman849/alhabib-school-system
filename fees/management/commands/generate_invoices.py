from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from fees.services import generate_monthly_invoices
from finance.exceptions import FinanceError


class Command(BaseCommand):
    help = 'Generate recurring student invoices for a month in the current academic year.'

    def add_arguments(self, parser):
        parser.add_argument('--month', help='Invoice month in YYYY-MM format. Defaults to the current local month.')

    def handle(self, *args, **options):
        try:
            month = date.fromisoformat(options['month'] + '-01') if options['month'] else timezone.localdate()
            count = generate_monthly_invoices(month)
        except (ValueError, FinanceError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(f'Created {count} invoice(s) for {month:%B %Y}.'))
