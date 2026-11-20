from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from exams.exceptions import ExamError
from exams.services import calculate_teacher_rankings


class Command(BaseCommand):
    help = 'Calculate teacher rankings for a month using attendance and weekly tests.'

    def add_arguments(self, parser):
        parser.add_argument('--month', help='Ranking month in YYYY-MM format. Defaults to the current month.')

    def handle(self, *args, **options):
        try:
            month = date.fromisoformat(options['month'] + '-01') if options['month'] else timezone.localdate()
            count = calculate_teacher_rankings(month)
        except (ValueError, ExamError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(f'Calculated rankings for {count} teacher(s).'))
