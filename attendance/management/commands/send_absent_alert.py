from django.core.management.base import BaseCommand

from attendance.services import send_absent_alert


class Command(BaseCommand):
    help = 'Notify administrators of active teachers with no attendance record on a working day.'

    def handle(self, *args, **options):
        self.stdout.write(f'Created {send_absent_alert()} attendance notifications.')
