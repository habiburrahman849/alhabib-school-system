from datetime import date, time
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import SystemSettings, UserProfile
from staff.models import Staff, TeacherAssignment
from .models import AcademicYear, Period, SchoolClass, Section, Subject, Timetable


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class TimetableViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('admin', password='password')
        cls.teacher = User.objects.create_user('teacher', password='password')
        cls.staff = Staff.objects.create(full_name='Teacher One', staff_type=Staff.Type.TEACHER)
        UserProfile.objects.create(user=cls.teacher, role='Teacher', staff=cls.staff)
        year = AcademicYear.objects.create(year_name='Current', start_date=date(2026, 1, 1),
                                           end_date=date(2026, 12, 31), is_current=True)
        cls.school_class = SchoolClass.objects.create(class_name='First')
        section = Section.objects.create(school_class=cls.school_class, section_name='A')
        subject = Subject.objects.create(subject_name='Math', subject_code='M')
        cls.assignment = TeacherAssignment.objects.create(staff=cls.staff, school_class=cls.school_class,
                                                          section=section, subject=subject, academic_year=year)
        cls.period = Period.objects.create(period_no=1, start_time=time(9), end_time=time(10))
        cls.slot = Timetable.objects.create(academic_year=year, school_class=cls.school_class, section=section,
                                            subject=subject, staff=cls.staff, period=cls.period, day_of_week=0)

    def test_teacher_cannot_access_admin_views(self):
        self.client.force_login(self.teacher)
        for name, args in [('timetable', []), ('timetable_print', []), ('timetable_periods', []),
                           ('timetable_period_edit', [1]), ('timetable_slot_create', []),
                           ('timetable_slot_edit', [1]), ('timetable_slot_remove', [1])]:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse('academics:' + name, args=args)).status_code, 403)
                self.assertEqual(self.client.post(reverse('academics:' + name, args=args)).status_code, 403)

    def test_personal_view_is_scoped_to_linked_staff(self):
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(reverse('academics:timetable_mine') + '?teacher=999'), 'Math')
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('academics:timetable_mine')).status_code, 403)

    def test_admin_filter_print_and_slot_validation(self):
        self.client.force_login(self.admin)
        query = {'school_class': self.school_class.pk, 'teacher': self.staff.pk}
        self.assertContains(self.client.get(reverse('academics:timetable'), query), 'Timetable')
        self.assertContains(self.client.get(reverse('academics:timetable_print'), query), 'A4 landscape')
        with patch('academics.services.assign_slot', side_effect=ValidationError('Teacher is already booked.')):
            response = self.client.post(reverse('academics:timetable_slot_create'), {
                'day': '0', 'period': '1', 'assignment': self.assignment.pk,
            })
            self.assertContains(response, 'Teacher is already booked.')
        self.assertEqual(self.client.get(reverse('academics:timetable_slot_remove', args=[1])).status_code, 405)

    def test_create_and_edit_use_backend(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('academics:timetable_periods'), {
            'period_no': 2, 'start_time': '10:00', 'end_time': '11:00',
        })
        self.assertRedirects(response, reverse('academics:timetable_periods'))
        response = self.client.post(reverse('academics:timetable_slot_create'), {
            'day': '1', 'period': '2', 'assignment': self.assignment.pk,
        })
        self.assertRedirects(response, reverse('academics:timetable'))
        slot = Timetable.objects.get(day_of_week=1)
        response = self.client.post(reverse('academics:timetable_slot_edit', args=[slot.pk]), {
            'day': '2', 'period': '2', 'assignment': self.assignment.pk,
        })
        self.assertRedirects(response, reverse('academics:timetable'))
        slot.refresh_from_db()
        self.assertEqual(slot.day_of_week, 2)

    def test_historical_year_and_section_filters_and_slot_editing(self):
        year = AcademicYear.objects.create(year_name='Past', start_date=date(2025, 1, 1),
                                           end_date=date(2025, 12, 31))
        section = Section.objects.create(school_class=self.school_class, section_name='B')
        subject = Subject.objects.create(subject_name='History', subject_code='H')
        assignment = TeacherAssignment.objects.create(staff=self.staff, school_class=self.school_class,
                                                      section=section, subject=subject, academic_year=year)
        slot = Timetable.objects.create(academic_year=year, school_class=self.school_class, section=section,
                                        subject=subject, staff=self.staff, period=self.period, day_of_week=0)
        self.client.force_login(self.admin)
        query = {'academic_year': year.pk, 'school_class': self.school_class.pk, 'section': section.pk}
        for name in ('timetable', 'timetable_print'):
            response = self.client.get(reverse('academics:' + name), query)
            self.assertContains(response, 'History')
            self.assertNotContains(response, 'Math')
        self.assertContains(self.client.get(reverse('academics:timetable'), {
            'academic_year': year.pk, 'teacher': self.staff.pk,
        }), 'History')
        query['section'] = self.assignment.section_id
        self.assertNotContains(self.client.get(reverse('academics:timetable'), query), 'History')
        url = reverse('academics:timetable_slot_edit', args=[slot.pk])
        self.assertContains(self.client.get(url), 'History')
        response = self.client.post(url, {'day': '2', 'period': '1', 'assignment': assignment.pk})
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertEqual(slot.day_of_week, 2)
        url = reverse('academics:timetable_slot_create') + f'?academic_year={year.pk}'
        self.assertContains(self.client.get(url), 'History')
        response = self.client.post(url, {'day': '3', 'period': '1', 'assignment': self.assignment.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Timetable.objects.filter(academic_year=year, day_of_week=3).exists())
        response = self.client.post(url, {'day': '3', 'period': '1', 'assignment': assignment.pk})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Timetable.objects.filter(academic_year=year, day_of_week=3).exists())
        self.client.force_login(self.teacher)
        self.assertNotContains(self.client.get(reverse('academics:timetable_mine')), 'History')

    def test_period_default_duration_is_configurable(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('academics:timetable_periods'))
        self.assertEqual(response.context['period_minutes'], 45)
        SystemSettings.objects.create(setting_key='PeriodMinutes', setting_value='55')
        response = self.client.get(reverse('academics:timetable_periods'))
        self.assertEqual(response.context['period_minutes'], 55)
        self.assertContains(response, 'const duration = 55;')
        self.assertContains(response, "start.addEventListener('change', updateEnd)")
        self.assertContains(response, 'id_start_time')
        self.assertContains(response, 'id_end_time')