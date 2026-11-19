from datetime import date
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import AuditLog, SystemSettings

from .models import AcademicYear, ClassSubject, SchoolClass, Section, Subject


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class AcademicSetupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal', password='School$Portal123')

    def setUp(self):
        self.client.force_login(self.admin)

    def create_record(self, key, data):
        self.assertRedirects(self.client.post(reverse('academics:create', args=[key]), data),
                             reverse('academics:list', args=[key]))

    def change_status(self, key, record, active):
        url = reverse('academics:status', args=[key, record.pk])
        self.assertRedirects(self.client.post(url, {'active': str(active).lower()}),
                             reverse('academics:list', args=[key]))
        record.refresh_from_db()

    def test_create_edit_list_and_toggle_academic_records(self):
        self.create_record('classes', {'class_name': '1st', 'display_order': 1})
        group = SchoolClass.objects.get()
        self.create_record('sections', {
            'school_class': group.pk, 'section_name': 'A', 'gender_type': 'Combined', 'capacity': 40,
        })
        self.create_record('subjects', {'subject_name': 'Mathematics', 'subject_code': 'MTH'})
        subject = Subject.objects.get()
        self.create_record('years', {'year_name': '2026-2027', 'start_date': '2026-07-01', 'end_date': '2027-06-30'})
        year = AcademicYear.objects.get()
        year_edit = reverse('academics:edit', args=['years', year.pk])
        self.assertRedirects(self.client.post(year_edit, {
            'year_name': '2026-2027', 'start_date': '2026-07-01', 'end_date': '2027-07-02',
        }), reverse('academics:list', args=['years']))
        year.refresh_from_db()
        self.assertEqual(year.end_date, date(2027, 7, 2))
        self.change_status('years', year, True)
        mapping = {'school_class': group.pk, 'subject': subject.pk, 'academic_year': year.pk}
        self.create_record('class-subjects', mapping)

        for key, record, data, field, value in [
            ('classes', group, {'class_name': 'First', 'display_order': 2}, 'class_name', 'First'),
            ('sections', Section.objects.get(), {'school_class': group.pk, 'section_name': 'B',
                                                 'gender_type': 'Girls', 'capacity': 30}, 'capacity', 30),
            ('subjects', subject, {'subject_name': 'Math', 'subject_code': 'MTH'}, 'subject_name', 'Math'),
            ('class-subjects', ClassSubject.objects.get(),
             {**mapping, 'subject': Subject.objects.create(subject_name='English', subject_code='ENG').pk},
             'subject__subject_name', 'English'),
        ]:
            with self.subTest(key=key):
                url = reverse('academics:edit', args=[key, record.pk])
                self.assertEqual(self.client.get(url).status_code, 200)
                self.assertRedirects(self.client.post(url, data), reverse('academics:list', args=[key]))
                self.assertTrue(type(record).objects.filter(pk=record.pk, **{field: value}).exists())
                self.change_status(key, record, False)
                self.assertFalse(record.is_active)
                self.change_status(key, record, True)
                self.assertTrue(record.is_active)
        self.assertGreaterEqual(AuditLog.objects.filter(user=self.admin, action='Create').count(), 5)
        self.assertGreaterEqual(AuditLog.objects.filter(user=self.admin, action='Update').count(), 13)

    def test_current_year_switch_preserves_mappings_and_rejects_stale_submissions(self):
        start, end = date(2026, 7, 1), date(2027, 6, 30)
        first = AcademicYear.objects.create(year_name='First year', start_date=start, end_date=end, is_current=True)
        second = AcademicYear.objects.create(year_name='Next year', start_date=start, end_date=end)
        school_class = SchoolClass.objects.create(class_name='PG')
        subject = Subject.objects.create(subject_name='Reading', subject_code='RD')
        mapping = {'school_class': school_class.pk, 'subject': subject.pk, 'academic_year': first.pk}
        self.create_record('class-subjects', mapping)
        create_url = reverse('academics:create', args=['class-subjects'])
        self.assertContains(self.client.post(create_url, mapping), 'already assigned')
        self.change_status('years', second, True)
        first.refresh_from_db()
        self.assertFalse(first.is_current)
        self.assertTrue(second.is_current)
        self.assertEqual(ClassSubject.objects.get().academic_year, first)
        first.is_current = True
        first.full_clean()  # A normal model form can make this year current again.
        self.assertContains(self.client.post(create_url, mapping, follow=True), 'The current academic year changed')
        edit = reverse('academics:edit', args=['class-subjects', ClassSubject.objects.get().pk])
        self.assertEqual(self.client.get(edit).status_code, 404)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AcademicYear.objects.filter(pk=first.pk).update(is_current=True)
        self.change_status('years', second, False)
        self.assertContains(self.client.get(reverse('academics:list', args=['class-subjects'])), 'No current academic year')

    def test_seed_is_repeatable_and_preserves_existing_values(self):
        SystemSettings.objects.create(setting_key='PeriodMinutes', setting_value='55')
        SchoolClass.objects.create(class_name='PG', display_order=99)
        output = StringIO()
        call_command('seed_phase1', stdout=output)
        call_command('seed_phase1', stdout=output)
        self.assertEqual(SystemSettings.objects.count(), 13)
        self.assertEqual(SchoolClass.objects.count(), 13)
        self.assertEqual(SchoolClass.objects.get(class_name='PG').display_order, 99)
        self.assertEqual(SystemSettings.objects.get(pk='PeriodMinutes').setting_value, '55')
        self.assertEqual(AcademicYear.objects.filter(is_current=True).count(), 1)
        self.assertIn('Created 0 settings, 0 classes, and 0 academic years.', output.getvalue())
