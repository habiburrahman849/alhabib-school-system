from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse

from academics.models import AcademicYear, SchoolClass, Section, Subject
from accounts.models import AuditLog, UserProfile
from attendance.models import Holiday, StaffAttendance
from staff.models import Staff, TeacherAssignment
from students.models import Guardian, Student, StudentEnrollment

from .exceptions import ExamAccessDenied, ExamError, ExamLocked
from .models import Exam, ExamResult, ExamSubject, GradingScale, Mark, TeacherRanking, WeeklyTest
from .services import (
    calculate_teacher_rankings, finalize_exam, generate_weekly_tests, mark_missed_weekly_tests, percentages,
    save_marks, weekly_leaderboard,
)


class ExamsWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal')
        cls.teacher = User.objects.create_user('maths-teacher')
        cls.other_teacher = User.objects.create_user('science-teacher')
        cls.staff = Staff.objects.create(full_name='Amina Teacher', staff_type='Teacher', cnic='12345-2234567-1',
                                         phone='03001234567', join_date=date(2026, 7, 1))
        cls.other_staff = Staff.objects.create(full_name='Nadia Teacher', staff_type='Teacher', cnic='12345-2234567-2',
                                               phone='03001234568', join_date=date(2026, 7, 1))
        UserProfile.objects.create(user=cls.teacher, staff=cls.staff, role='Teacher')
        UserProfile.objects.create(user=cls.other_teacher, staff=cls.other_staff, role='Teacher')
        cls.year = AcademicYear.objects.create(year_name='2026–27', start_date=date(2026, 7, 1),
                                               end_date=date(2027, 6, 30), is_current=True)
        cls.school_class = SchoolClass.objects.create(class_name='Grade One')
        cls.a = Section.objects.create(school_class=cls.school_class, section_name='A')
        cls.b = Section.objects.create(school_class=cls.school_class, section_name='B')
        cls.maths = Subject.objects.create(subject_name='Maths', subject_code='MTH')
        cls.science = Subject.objects.create(subject_name='Science', subject_code='SCI')
        TeacherAssignment.objects.create(staff=cls.staff, school_class=cls.school_class, section=cls.a,
                                         subject=cls.maths, academic_year=cls.year)
        TeacherAssignment.objects.create(staff=cls.other_staff, school_class=cls.school_class, section=cls.b,
                                         subject=cls.science, academic_year=cls.year)
        guardian = Guardian.objects.create(full_name='Salman Khan', cnic='12345-1234567-1', phone='03001234567',
                                            relation='Father', address='Main Street')
        cls.enrollments = []
        for index, (name, section) in enumerate((('Sara', cls.a), ('Noor', cls.a), ('Sana', cls.a), ('Alia', cls.b)), 1):
            student = Student.objects.create(
                first_name=name, last_name='Khan', gender='Female', date_of_birth=date(2020, 1, 1),
                admission_date=date(2026, 7, 3), admission_class=cls.school_class, guardian=guardian, father_name='Salman Khan',
            )
            cls.enrollments.append(StudentEnrollment.objects.create(
                student=student, academic_year=cls.year, school_class=cls.school_class, section=section, roll_no=index,
            ))
        cls.exam = Exam.objects.create(name='First Term', exam_type=Exam.Type.FIRST_TERM, academic_year=cls.year,
                                      start_date=date(2026, 11, 16), end_date=date(2026, 11, 21))
        cls.math_schedule = ExamSubject.objects.create(
            exam=cls.exam, school_class=cls.school_class, subject=cls.maths,
            total_marks=20, pass_marks=8, exam_date=date(2026, 11, 17),
        )
        cls.science_schedule = ExamSubject.objects.create(
            exam=cls.exam, school_class=cls.school_class, subject=cls.science,
            total_marks=20, pass_marks=8, exam_date=date(2026, 11, 18),
        )

    def entry(self, index, subject, score, *, absent=False):
        return {
            'enrollment_id': self.enrollments[index].pk, 'subject_id': subject.pk,
            'obtained_marks': score, 'is_absent': absent,
        }

    def test_teacher_access_and_atomic_batch_mark_validation(self):
        self.client.force_login(self.teacher)
        own = reverse('exams:marks', args=[self.math_schedule.pk, self.a.pk])
        wrong_section = reverse('exams:marks', args=[self.math_schedule.pk, self.b.pk])
        wrong_subject = reverse('exams:marks', args=[self.science_schedule.pk, self.a.pk])
        self.assertContains(self.client.get(own), 'Sara Khan')
        self.assertNotContains(self.client.get(own), 'Alia Khan')
        for url in (wrong_section, wrong_subject, reverse('exams:results'), reverse('exams:finalize', args=[self.exam.pk])):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url).status_code, 403)
        outside = f'mark_{self.enrollments[-1].pk}'
        self.assertEqual(self.client.post(own, {outside: '17.50'}).status_code, 403)
        with self.assertRaises(ExamAccessDenied):
            save_marks(self.teacher, self.exam, [self.entry(3, self.maths, '17.50')])
        with self.assertRaises(ExamError):
            save_marks(self.teacher, self.exam, [self.entry(0, self.maths, '16.25'), self.entry(1, self.maths, '20.01')])
        self.assertFalse(Mark.objects.exists())
        response = self.client.post(own, {f'mark_{self.enrollments[0].pk}': '17.50'})
        self.assertRedirects(response, own)
        self.assertEqual(Mark.objects.get().obtained_marks, Decimal('17.50'))
        self.assertTrue(AuditLog.objects.filter(table_name='exams_mark', user=self.teacher).exists())

    def test_finalize_grades_tied_class_ranks_and_subject_failure(self):
        call_command('seed_phase5', stdout=StringIO())
        rows = [
            self.entry(0, self.maths, '18'), self.entry(0, self.science, '18'),
            self.entry(1, self.maths, '20'), self.entry(1, self.science, '5'),
            self.entry(2, self.maths, '16'), self.entry(2, self.science, None, absent=True),
            self.entry(3, self.maths, '18'), self.entry(3, self.science, '18'),
        ]
        save_marks(self.admin, self.exam, rows)
        with self.assertRaises(ExamAccessDenied):
            finalize_exam(self.exam, self.teacher)
        self.assertEqual(finalize_exam(self.exam, self.admin), 4)
        by_enrollment = {result.enrollment_id: result for result in ExamResult.objects.all()}
        first, failed_subject, absent, other_section = [by_enrollment[row.pk] for row in self.enrollments]
        self.assertEqual((first.percentage, first.grade, first.result_status, first.class_rank, first.section_rank),
                         (Decimal('90.00'), 'A+', 'Pass', 1, 1))
        self.assertEqual((failed_subject.percentage, failed_subject.result_status, failed_subject.class_rank),
                         (Decimal('62.50'), 'Fail', 3))
        self.assertEqual((absent.total_obtained, absent.total_max, absent.section_rank, absent.result_status),
                         (Decimal('16.00'), Decimal('40.00'), 3, 'Fail'))
        self.assertEqual((other_section.class_rank, other_section.section_rank), (1, 1))
        self.assertEqual(percentages([Decimal('0.00'), Decimal('2.00')], [0, 3]),
                         [Decimal('0.00'), Decimal('66.67')])
        self.exam.refresh_from_db()
        self.assertTrue(self.exam.is_locked)
        with self.assertRaises(ExamLocked):
            save_marks(self.teacher, self.exam, [self.entry(0, self.maths, '19')])
        with self.assertRaises(ExamAccessDenied):
            save_marks(self.teacher, self.exam, [self.entry(3, self.maths, '19')])
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('exams:results'), {'exam': self.exam.pk}), '90.00%')
        self.assertContains(self.client.get(reverse('students:profile', args=[first.enrollment.student_id])), '90.00%')
        with self.assertRaises(ProtectedError):
            self.exam.delete()
        self.assertTrue(AuditLog.objects.filter(table_name='exams_exam', user=self.admin, action='Update').exists())

    def test_weekly_jobs_leaderboard_and_scoped_teacher_completion(self):
        week = date(2026, 11, 16)
        self.assertEqual(generate_weekly_tests(week, self.admin), 2)
        Holiday.objects.create(holiday_date=week, title='School closed')
        self.assertEqual(generate_weekly_tests(week, self.admin), 0)
        exam = Exam.objects.get(exam_type=Exam.Type.WEEKLY)
        slots = WeeklyTest.objects.filter(exam=exam)
        self.assertEqual(slots.count(), 2)
        self.assertEqual(slots.get(staff=self.staff).due_date, date(2026, 11, 21))
        save_marks(self.teacher, exam, [self.entry(i, self.maths, score) for i, score in enumerate(('18', '17', '16'))])
        self.assertEqual(slots.get(staff=self.staff).status, WeeklyTest.Status.DONE)
        self.assertEqual(slots.get(staff=self.other_staff).status, WeeklyTest.Status.DUE)
        self.assertEqual(mark_missed_weekly_tests(date(2026, 11, 22)), 1)
        self.assertEqual(mark_missed_weekly_tests(date(2026, 11, 22)), 0)
        self.assertEqual(slots.get(staff=self.other_staff).status, WeeklyTest.Status.MISSED)
        save_marks(self.other_teacher, exam, [self.entry(3, self.science, '19')])
        leaders = weekly_leaderboard({'week_start': week, 'school_class': self.school_class})
        self.assertEqual([row['percentage'] for row in leaders], [Decimal('95.00'), Decimal('90.00'), Decimal('85.00')])
        self.assertEqual(len(weekly_leaderboard({'week_start': week, 'section': self.b})), 1)
        self.client.force_login(self.teacher)
        own = self.client.get(reverse('exams:my_weekly'), {'week': week.isoformat()})
        self.assertContains(own, 'Enter marks')
        self.assertNotContains(own, 'Science')
        self.assertTrue(AuditLog.objects.filter(table_name='exams_weeklytest', new_value__contains='generate_weekly_tests').exists())

    def test_monthly_teacher_ranking_uses_workdays_and_test_completion(self):
        month = date(2026, 11, 1)
        Holiday.objects.create(holiday_date=date(2026, 11, 4), title='School closed')
        exam_day = date(2026, 11, 2)
        generate_weekly_tests(exam_day, self.admin)
        weekly = Exam.objects.get(exam_type=Exam.Type.WEEKLY)
        save_marks(self.teacher, weekly, [self.entry(0, self.maths, '18')])
        for staff, day, hours in (
            (self.staff, date(2026, 11, 2), '6'), (self.staff, date(2026, 11, 4), '10'),
            (self.other_staff, date(2026, 11, 2), '6'), (self.other_staff, date(2026, 11, 3), '6'),
        ):
            StaffAttendance.objects.create(staff=staff, attendance_date=day, hours_worked=Decimal(hours),
                                           status='Present', source='Manual')
        self.assertEqual(calculate_teacher_rankings(month, self.admin, today=date(2026, 11, 7)), 2)
        first = TeacherRanking.objects.get(month=month, staff=self.staff)
        second = TeacherRanking.objects.get(month=month, staff=self.other_staff)
        self.assertEqual((first.hours_worked, first.present_days, first.tests_done, first.score, first.rank),
                         (Decimal('6.00'), 1, 1, Decimal('60.00'), 1))
        self.assertEqual((second.tests_due, second.tests_done, second.score, second.rank),
                         (1, 0, Decimal('20.00'), 2))
        calculate_teacher_rankings(month, self.admin, today=date(2026, 11, 7))
        self.assertEqual(TeacherRanking.objects.count(), 2)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('exams:teacher_rankings'), {'month': '2026-11'}), '60.00%')

    def test_default_grades_seed_and_overlap_validation(self):
        call_command('seed_phase5', stdout=StringIO())
        call_command('seed_phase5', stdout=StringIO())
        self.assertEqual(GradingScale.objects.count(), 7)
        self.client.force_login(self.admin)
        response = self.client.post(reverse('exams:add_grade'), {
            'grade': 'Other', 'min_percent': '85.00', 'max_percent': '92.00',
        })
        self.assertContains(response, 'overlaps another grade')
        self.assertEqual(GradingScale.objects.count(), 7)

    def test_finalize_zero_possible_marks_without_dividing_by_zero(self):
        ExamSubject.objects.filter(exam=self.exam).update(total_marks=0, pass_marks=0)
        save_marks(self.admin, self.exam, [
            self.entry(0, self.maths, '0.00'), self.entry(0, self.science, '0.00'),
        ])
        finalize_exam(self.exam, self.admin)
        result = ExamResult.objects.get(exam=self.exam)
        self.assertEqual((result.total_max, result.percentage), (Decimal('0.00'), Decimal('0.00')))
