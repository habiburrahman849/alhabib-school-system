from django.core.management.base import BaseCommand

from exams.services import mark_missed_weekly_tests


class Command(BaseCommand):
    help = 'Mark overdue pending weekly tests as missed.'

    def handle(self, *args, **options):
        count = mark_missed_weekly_tests()
        self.stdout.write(self.style.SUCCESS(f'Marked {count} weekly test(s) as missed.'))
