from datetime import time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import AcademicYear, Period, SchoolClass, Section, Subject, Timetable
from attendance.models import StaffAttendance
from documents.models import DisciplineCase
from exams.models import Exam, ExamResult, ExamSubject, TeacherRanking, WeeklyTest
from fees.models import FeeHead, Receipt, ReceiptItem, StudentFee
from staff.models import Staff, TeacherAssignment
from students.models import Guardian, Student, StudentEnrollment

from .models import UserProfile


class DashboardDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        today = timezone.localdate()
        cls.admin = User.objects.create_superuser('admin')
        cls.teacher = User.objects.create_user('teacher')
        cls.staff = Staff.objects.create(full_name='Teacher One', staff_type=Staff.Type.TEACHER, join_date=today)
        UserProfile.objects.create(user=cls.teacher, role='Teacher', staff=cls.staff)
        cls.year = AcademicYear.objects.create(year_name='Current', start_date=today, end_date=today, is_current=True)
        cls.school_class = SchoolClass.objects.create(class_name='Class 1')
        cls.section = Section.objects.create(school_class=cls.school_class, section_name='A')
        cls.subject = Subject.objects.create(subject_name='Math', subject_code='M')
        TeacherAssignment.objects.create(staff=cls.staff, academic_year=cls.year, school_class=cls.school_class,
                                         section=cls.section, subject=cls.subject)
        WeeklyTest.objects.create(staff=cls.staff, academic_year=cls.year, school_class=cls.school_class,
                                  section=cls.section, subject=cls.subject, week_start=today, due_date=today)
        other = Staff.objects.create(full_name='Other Teacher', staff_type=Staff.Type.TEACHER, join_date=today)
        WeeklyTest.objects.create(staff=other, academic_year=cls.year, school_class=cls.school_class,
                                  section=cls.section, subject=cls.subject, week_start=today, due_date=today)
        Exam.objects.create(name='Upcoming exam', exam_type=Exam.Type.FINAL_TERM, academic_year=cls.year,
                            start_date=today, end_date=today)
        guardian = Guardian.objects.create(full_name='Parent', cnic='123', phone='1', address='Address', relation='Father')
        student = Student.objects.create(first_name='Pupil', gender='Male', date_of_birth=today, admission_date=today,
                                         admission_class=cls.school_class, guardian=guardian, father_name='Parent', home_address='A')
        enrollment = StudentEnrollment.objects.create(student=student, academic_year=cls.year, school_class=cls.school_class,
                                                       section=cls.section, roll_no=1)
        cls.enrollment = enrollment
        head = FeeHead.objects.create(name='Tuition')
        fee = StudentFee.objects.create(enrollment=enrollment, fee_head=head, month_year=today.replace(day=1),
                                        gross_amount=100, net_amount=100, due_date=today - timedelta(days=1), source='Regular')
        receipt = Receipt.objects.create(receipt_no='R1', student=student, receipt_date=today, total_amount=30,
                                         payment_mode='Cash', received_by=cls.admin)
        ReceiptItem.objects.create(receipt=receipt, student_fee=fee, amount_paid=30)
        cancelled = Receipt.objects.create(receipt_no='R2', student=student, receipt_date=today, total_amount=20,
                                           payment_mode='Cash', received_by=cls.admin, is_cancelled=True)
        ReceiptItem.objects.create(receipt=cancelled, student_fee=fee, amount_paid=20)

    def test_admin_tables_and_balances(self):
        self.client.force_login(self.admin)
        principal = self.client.get(reverse('accounts:principal'))
        self.assertContains(principal, 'Upcoming exam')
        response = self.client.get(reverse('accounts:accountant'))
        self.assertEqual(response.context['outstanding_total'], Decimal('70'))
        self.assertContains(response, 'R1')
        self.assertNotContains(response, 'R2')
        self.assertEqual(list(response.context['overdue_invoices'])[0].balance, Decimal('70'))

    def test_teacher_data_is_scoped_and_finance_is_forbidden(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse('accounts:teacher_dashboard'))
        self.assertEqual(response.context['assignment_count'], 1)
        self.assertEqual(response.context['tests_due'], 1)
        self.assertEqual(len(response.context['weekly_tests']), 1)
        self.assertNotContains(response, 'R1')
        self.assertEqual(self.client.get(reverse('accounts:accountant')).status_code, 403)
        self.assertEqual(self.client.get(reverse('accounts:principal')).status_code, 403)

    def test_no_current_year_or_linked_staff(self):
        self.year.is_current = False
        self.year.save()
        self.teacher.profile.staff = None
        self.teacher.profile.save()
        self.client.force_login(self.teacher)
        response = self.client.get(reverse('accounts:teacher_dashboard'))
        self.assertEqual(response.context['tests_due'], 0)
        self.assertContains(response, 'No weekly tests for this session.')

    def test_principal_attendance_cases_and_results(self):
        today = timezone.localdate()
        StaffAttendance.objects.create(staff=self.staff, attendance_date=today, status='Late', source='Manual')
        DisciplineCase.objects.create(enrollment=self.enrollment, reported_by=self.teacher, case_date=today,
                                      description='Proposed incident')
        exam = Exam.objects.get(name='Upcoming exam')
        exam.is_locked = True
        exam.save()
        ExamResult.objects.create(exam=exam, enrollment=self.enrollment, total_obtained=80, total_max=100,
                                  percentage=80, grade='A', class_rank=1, section_rank=1, result_status='Pass')
        self.client.force_login(self.admin)
        now = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0)
        with patch('accounts.selectors.is_working_day', return_value=True), patch('django.utils.timezone.now', return_value=now):
            response = self.client.get(reverse('accounts:principal'))
        self.assertEqual(response.context['attendance_counts']['late'], 1)
        self.assertEqual(response.context['proposed_count'], 1)
        self.assertContains(response, 'Proposed incident')
        self.assertContains(response, 'Other Teacher')
        self.assertEqual(response.context['performance_trend'][0]['average'], Decimal('80'))

    def test_accountant_totals(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('accounts:accountant'))
        self.assertEqual(response.context['overdue_count'], 1)
        self.assertEqual(response.context['overdue_total'], Decimal('70'))
        self.assertEqual(response.context['monthly_collected'], Decimal('30'))
        self.assertEqual(response.context['monthly_billed'], Decimal('100'))
        self.assertContains(response, 'No collection target is configured')

    def test_teacher_timetable_pending_and_rank(self):
        today = timezone.localdate()
        exam = Exam.objects.get(name='Upcoming exam')
        ExamSubject.objects.create(exam=exam, school_class=self.school_class, subject=self.subject,
                                   total_marks=100, pass_marks=40, exam_date=today)
        TeacherRanking.objects.create(staff=self.staff, month=today.replace(day=1), hours_worked=10,
                                      present_days=1, tests_due=1, tests_done=0, score=50, rank=2)
        if today.weekday() < 6:
            period = Period.objects.create(period_no=1, start_time=time(9), end_time=time(10))
            Timetable.objects.create(academic_year=self.year, school_class=self.school_class, section=self.section,
                                     subject=self.subject, staff=self.staff, period=period, day_of_week=today.weekday())
        self.client.force_login(self.teacher)
        response = self.client.get(reverse('accounts:teacher_dashboard'))
        self.assertEqual(response.context['marks_pending'], 1)
        self.assertEqual(response.context['teacher_rank'].rank, 2)
        self.assertEqual(len(response.context['today_timetable']), int(today.weekday() < 6))