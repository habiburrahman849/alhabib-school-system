from datetime import date, time

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from accounts.models import AuditLog
from staff.models import Staff

from .models import AcademicYear, Period, SchoolClass, Section, Subject, Timetable
from .services import ClassClashError, TeacherClashError, assign_slot, remove_slot, save_period


class TimetableServiceTests(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(year_name='2026', start_date=date(2026, 1, 1),
                                                end_date=date(2026, 12, 31))
        self.school_class = SchoolClass.objects.create(class_name='First')
        self.section = Section.objects.create(school_class=self.school_class, section_name='A')
        self.other_section = Section.objects.create(school_class=self.school_class, section_name='B')
        self.subject = Subject.objects.create(subject_name='Math', subject_code='M')
        self.teacher = Staff.objects.create(full_name='Teacher')
        self.other_teacher = Staff.objects.create(full_name='Other')
        self.period = save_period(actor=None, period_no=1, start_time=time(8), end_time=time(9))
        self.fields = dict(actor=None, academic_year=self.year, school_class=self.school_class,
                           section=self.section, subject=self.subject, staff=self.teacher,
                           period=self.period, day_of_week=0)

    def test_clashes_and_update(self):
        slot = assign_slot(**self.fields)
        with self.assertRaises(TeacherClashError):
            assign_slot(**{**self.fields, 'section': self.other_section})
        with self.assertRaises(ClassClashError):
            assign_slot(**{**self.fields, 'staff': self.other_teacher})
        assign_slot(**{**self.fields, 'slot': slot, 'day_of_week': 1})
        self.assertEqual(Timetable.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(table_name=Timetable._meta.db_table).count(), 2)

    def test_invalid_break_day_time_and_section(self):
        with self.assertRaises(ValidationError):
            save_period(actor=None, period_no=2, start_time=time(9), end_time=time(8))
        break_period = save_period(actor=None, period_no=2, start_time=time(9), end_time=time(10), is_break=True)
        with self.assertRaises(ValidationError):
            assign_slot(**{**self.fields, 'period': break_period})
        with self.assertRaises(ValidationError):
            assign_slot(**{**self.fields, 'day_of_week': 6})
        other_class = SchoolClass.objects.create(class_name='Second')
        with self.assertRaises(ValidationError):
            assign_slot(**{**self.fields, 'school_class': other_class})
        assign_slot(**self.fields)
        with self.assertRaises(ValidationError):
            save_period(actor=None, period_no=1, start_time=time(8), end_time=time(9), is_break=True)
        self.assertFalse(Period.objects.get(pk=1).is_break)

    def test_database_unique_constraints(self):
        assign_slot(**self.fields)
        values = {key: value for key, value in self.fields.items() if key != 'actor'}
        for overrides in ({'section': self.other_section}, {'staff': self.other_teacher}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Timetable.objects.create(**{**values, **overrides})

    def test_removal_is_audited(self):
        slot = assign_slot(**self.fields)
        pk = slot.pk
        remove_slot(actor=None, slot=slot)
        self.assertFalse(Timetable.objects.filter(pk=pk).exists())
        self.assertTrue(AuditLog.objects.filter(table_name=Timetable._meta.db_table,
                                                record_id=str(pk), action='Delete').exists())