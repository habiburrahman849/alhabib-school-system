from datetime import date

from django.core.management.base import BaseCommand, CommandError

from exams.exceptions import ExamError
from exams.services import generate_weekly_tests


class Command(BaseCommand):
    help = 'Generate weekly tests for active teaching assignments. Defaults to this week.'

    def add_arguments(self, parser):
        parser.add_argument('--week', help='Any date within the week, in YYYY-MM-DD format.')
        parser.add_argument('--total-marks', type=int, default=20)
        parser.add_argument('--pass-marks', type=int, default=8)

    def handle(self, *args, **options):
        try:
            week = date.fromisoformat(options['week']) if options['week'] else None
            count = generate_weekly_tests(week, total_marks=options['total_marks'], pass_marks=options['pass_marks'])
        except (ValueError, ExamError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(f'Created {count} weekly test(s).'))
