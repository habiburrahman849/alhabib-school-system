from django.core.management.base import BaseCommand, CommandError

from attendance.services import seed_phase3
from staff.exceptions import StaffRuleError


class Command(BaseCommand):
    help = 'Add Phase 3 defaults and fictional staff, assignments, and attendance.'

    def handle(self, *args, **options):
        try:
            totals = seed_phase3()
        except StaffRuleError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(
            'Created ' + ', '.join(f'{count} {name}' for name, count in totals.items()) + '.'
        ))
