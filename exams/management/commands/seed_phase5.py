from django.core.management.base import BaseCommand

from exams.services import seed_grading_scales


class Command(BaseCommand):
    help = 'Install the default grading scale when no grade bands are configured.'

    def handle(self, *args, **options):
        count = seed_grading_scales()
        self.stdout.write(self.style.SUCCESS(f'Added {count} grade band(s).'))
