from datetime import date

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from academics.models import AcademicYear, SchoolClass
from accounts.audit import record_event, snapshot
from accounts.defaults import SYSTEM_DEFAULTS
from accounts.models import SystemSettings


DEFAULT_CLASSES = ('PG', 'Nursery', 'Prep', '1st', '2nd', '3rd', '4th', '5th',
                   '6th', '7th', '8th', '9th', '10th')


class Command(BaseCommand):
    help = 'Add missing Phase 1 settings, default classes, and a sample year to an empty calendar.'

    @transaction.atomic
    def handle(self, *args, **options):
        AcademicYear.lock_calendar()
        settings_count = classes_count = year_count = 0
        for key, (value, description) in SYSTEM_DEFAULTS.items():
            setting, created = SystemSettings.objects.get_or_create(
                setting_key=key, defaults={'setting_value': value, 'description': description},
            )
            if created:
                record_event(None, 'Create', setting, after=snapshot(setting, ('setting_value', 'description')))
                settings_count += 1
        for order, name in enumerate(DEFAULT_CLASSES, start=1):
            school_class, created = SchoolClass.objects.get_or_create(
                class_name=name, defaults={'display_order': order},
            )
            if created:
                record_event(None, 'Create', school_class,
                             after=snapshot(school_class, ('class_name', 'display_order', 'is_active')))
                classes_count += 1
        if not AcademicYear.objects.exists():
            today = timezone.localdate()
            start_year = today.year if today.month >= 7 else today.year - 1
            year = AcademicYear.objects.create(
                year_name=f'{start_year}-{start_year + 1}',
                start_date=date(start_year, 7, 1),
                end_date=date(start_year + 1, 6, 30),
                is_current=True,
            )
            record_event(None, 'Create', year, after=snapshot(year, ('year_name', 'start_date', 'end_date', 'is_current')))
            year_count = 1
        self.stdout.write(self.style.SUCCESS(
            f'Created {settings_count} settings, {classes_count} classes, and {year_count} academic years.'
        ))
