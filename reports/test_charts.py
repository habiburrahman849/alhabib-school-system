from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from academics.models import AcademicYear, SchoolClass, Section
from accounts.models import UserProfile
from attendance.models import StaffAttendance
from exams.models import Exam, ExamResult
from staff.models import Staff
from students.models import Student, StudentEnrollment


class ComparisonChartTests(TestCase):
    def test_comparisons_and_access(self):
        admin = User.objects.create_superuser('chart-admin', password='pw')
        teacher_user = User.objects.create_user('chart-teacher', password='pw')
        teacher = Staff.objects.create(full_name='Teacher', staff_type=Staff.Type.TEACHER)
        UserProfile.objects.create(user=teacher_user, role='Teacher', staff=teacher)
        year = AcademicYear.objects.create(year_name='2025', start_date=date(2025, 1, 1), end_date=date(2025, 12, 31))
        school_class = SchoolClass.objects.create(class_name='One')
        section = Section.objects.create(school_class=school_class, section_name='A')
        student = Student.objects.create(first_name='Student', gender='Male', status='Draft')
        enrollment = StudentEnrollment.objects.create(student=student, academic_year=year, school_class=school_class, section=section, roll_no=1)
        exam = Exam.objects.create(name='Final', exam_type=Exam.Type.FINAL_TERM, academic_year=year, start_date=date(2025, 6, 1), end_date=date(2025, 6, 2))
        ExamResult.objects.create(exam=exam, enrollment=enrollment, total_obtained=80, total_max=100, percentage=80, grade='A', class_rank=1, section_rank=1, result_status='Pass')
        StaffAttendance.objects.create(staff=teacher, attendance_date=date(2025, 3, 1), hours_worked=Decimal('7.50'), status='Present', source='Manual')
        self.client.force_login(admin)
        response = self.client.get(reverse('report_charts'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['charts']['classes']['One'], [100.0])
        self.assertEqual(response.context['charts']['hours'], [7.5])
        self.assertContains(response, 'js/plotly.min.js')
        self.client.force_login(teacher_user)
        self.assertEqual(self.client.get(reverse('report_charts')).status_code, 403)