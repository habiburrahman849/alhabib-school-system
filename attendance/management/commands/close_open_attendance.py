from django.core.management.base import BaseCommand

from attendance.services import close_open_attendance


class Command(BaseCommand):
    help = 'Flag attendance entries missing a check-out for manual review. Run at 23:30 Asia/Karachi.'

    def handle(self, *args, **options):
        self.stdout.write(f'Marked {close_open_attendance()} entries as no check-out.')
