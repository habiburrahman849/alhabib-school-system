from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditLog, Notification, SystemSettings, UserProfile
from staff.exceptions import PermissionDeniedError, StaffRuleError
from staff.models import Staff

from .exceptions import AlreadyCheckedIn, AlreadyCheckedOut, NotCheckedIn
from .models import Holiday, StaffAttendance
from .selectors import monthly_ranking
from .services import admin_correct_attendance, check_in, check_out


def local_time(day, hour, minute=0, second=0):
    return timezone.make_aware(datetime(2026, 11, day, hour, minute, second))


class StaffAttendanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal', password='Principal$4582')
        cls.other_admin = User.objects.create_user('accountant', password='Office$4582')
        UserProfile.objects.create(user=cls.other_admin, role='Admin')
        cls.teacher = User.objects.create_user('teacher', password='Teacher$4582')
        cls.staff = Staff.objects.create(
            full_name='Sara Teacher', staff_type=Staff.Type.TEACHER, cnic='00000-0000001-0',
            phone='03000000001', join_date=date(2026, 10, 1), basic_salary=Decimal('30000.00'),
        )
        UserProfile.objects.create(user=cls.teacher, staff=cls.staff, role='Teacher')
        cls.other_staff = Staff.objects.create(
            full_name='Ali Teacher', staff_type=Staff.Type.TEACHER, cnic='00000-0000002-0',
            phone='03000000002', join_date=date(2026, 10, 1), basic_salary=Decimal('31000.00'),
        )

    def test_clock_refuses_invalid_order_and_calculates_decimal_hours(self):
        with patch('attendance.services.timezone.now', return_value=local_time(18, 9, 1)):
            with self.assertRaises(NotCheckedIn):
                check_out(self.staff, self.teacher)
            with self.assertRaises(PermissionDeniedError):
                check_in(self.other_staff, self.teacher)
            entry = check_in(self.staff, self.teacher)
            self.assertEqual(entry.status, 'Late')
            with self.assertRaises(AlreadyCheckedIn):
                check_in(self.staff, self.teacher)
        with patch('attendance.services.timezone.now', return_value=local_time(18, 15, 31)):
            entry = check_out(self.staff, self.teacher)
            self.assertEqual(entry.hours_worked, Decimal('6.50'))
            self.assertIsInstance(entry.hours_worked, Decimal)
            with self.assertRaises(AlreadyCheckedOut):
                check_out(self.staff, self.teacher)
        self.assertEqual(AuditLog.objects.filter(table_name='attendance_staffattendance', user=self.teacher).count(), 2)

    def test_cutoff_is_inclusive_and_uses_settings(self):
        with patch('attendance.services.timezone.now', return_value=local_time(17, 9)):
            self.assertEqual(check_in(self.staff, self.teacher).status, 'Present')
        SystemSettings.objects.filter(pk='LateAfterTime').update(setting_value='08:45')
        with patch('attendance.services.timezone.now', return_value=local_time(18, 8, 45, 1)):
            self.assertEqual(check_in(self.staff, self.teacher).status, 'Late')

    def test_teacher_is_scoped_and_admin_correction_requires_reason(self):
        with patch('attendance.services.timezone.now', return_value=local_time(18, 8, 55)):
            entry = check_in(self.staff, self.teacher)
        StaffAttendance.objects.create(staff=self.other_staff, attendance_date=date(2026, 11, 18),
                                       status='Leave', source='Manual', remarks='Private other staff note')
        url = reverse('attendance:correct', args=[self.staff.pk, '2026-11-18'])
        data = {'check_in': '2026-11-18T09:10:00', 'check_out': '2026-11-18T15:30:00', 'status': 'Late'}
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {**data, 'reason': 'Test correction'}).status_code, 403)
        history = self.client.get(reverse('attendance:mine'))
        self.assertNotContains(history, 'Private other staff note')
        self.assertContains(self.client.get(reverse('accounts:teacher_dashboard')), 'Attendance history')
        self.assertEqual(self.client.get(reverse('attendance:check_in')).status_code, 405)
        with self.assertRaises(PermissionDeniedError):
            admin_correct_attendance(entry, None, None, 'Absent', self.teacher, 'Override')

        self.client.force_login(self.admin)
        self.assertContains(self.client.post(url, data), 'This field is required.')
        with self.assertRaises(StaffRuleError):
            admin_correct_attendance(entry, None, None, 'Absent', self.admin, '   ')
        response = self.client.post(url, {**data, 'reason': 'Verified office register'})
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.hours_worked, Decimal('6.33'))
        self.assertEqual(entry.source, 'Manual')
        self.assertEqual(entry.manual_edited_by, self.admin)
        log = AuditLog.objects.get(table_name='attendance_staffattendance', action='Update', user=self.admin)
        self.assertIn('Verified office register', log.new_value)
        self.assertTrue(log.old_value)

    def test_absence_alert_skips_sunday_and_holidays_and_is_idempotent(self):
        Holiday.objects.create(holiday_date=date(2026, 11, 23), title='School holiday')
        for day in (22, 23):
            with patch('attendance.services.timezone.now', return_value=local_time(day, 12)):
                call_command('send_absent_alert', stdout=StringIO())
        self.assertFalse(Notification.objects.exists())
        StaffAttendance.objects.create(staff=self.other_staff, attendance_date=date(2026, 11, 24),
                                       status='Leave', source='Manual')
        with patch('attendance.services.timezone.now', return_value=local_time(24, 12)):
            call_command('send_absent_alert', stdout=StringIO())
            call_command('send_absent_alert', stdout=StringIO())
        self.assertEqual(set(Notification.objects.values_list('to_user_id', flat=True)),
                         {self.admin.pk, self.other_admin.pk})
        self.assertEqual(Notification.objects.count(), 2)
        self.assertIn(self.staff.full_name, Notification.objects.first().message)
        self.assertNotIn(self.other_staff.full_name, Notification.objects.first().message)
        self.assertEqual(AuditLog.objects.filter(table_name='attendance_attendancejobrun').count(), 3)

    def test_nightly_close_marks_only_open_rows_and_preserves_notes(self):
        opened = StaffAttendance.objects.create(
            staff=self.staff, attendance_date=date(2026, 11, 18), check_in_time=local_time(18, 8, 30),
            status='Present', source='Button', remarks='Keep this note',
        )
        closed = StaffAttendance.objects.create(
            staff=self.other_staff, attendance_date=date(2026, 11, 18), check_in_time=local_time(18, 8, 30),
            check_out_time=local_time(18, 14, 30), status='Present', source='Button',
        )
        with patch('attendance.services.timezone.now', return_value=local_time(18, 23, 30)):
            call_command('close_open_attendance', stdout=StringIO())
            call_command('close_open_attendance', stdout=StringIO())
        opened.refresh_from_db()
        closed.refresh_from_db()
        self.assertEqual(opened.remarks, 'Keep this note\nno check-out')
        self.assertIsNone(opened.check_out_time)
        self.assertEqual(closed.remarks, '')
        self.assertEqual(AuditLog.objects.filter(table_name='attendance_staffattendance', action='Update').count(), 1)

    def test_monthly_ranking_excludes_holidays_and_sundays(self):
        Holiday.objects.create(holiday_date=date(2026, 11, 23), title='School holiday')
        for day, hours in ((21, '5.75'), (22, '6.00'), (23, '7.00'), (24, '6.50')):
            StaffAttendance.objects.create(staff=self.staff, attendance_date=date(2026, 11, day),
                                           hours_worked=Decimal(hours), status='Present', source='Manual')
        rows, days, expected = monthly_ranking(date(2026, 11, 24))
        self.assertEqual(rows[0]['hours'], Decimal('12.25'))
        self.assertEqual(rows[0]['present_days'], 2)
        self.assertEqual(expected, Decimal(days) * Decimal('6'))
