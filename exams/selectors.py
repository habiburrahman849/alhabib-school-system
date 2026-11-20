from decimal import Decimal

from django.db.models import Count, Exists, OuterRef, Q, Subquery, Sum

from academics.models import AcademicYear, Section
from attendance.models import StaffAttendance
from attendance.selectors import attendance_records, holidays
from staff.models import Staff, TeacherAssignment
from staff.selectors import assignment_records
from students.models import Student, StudentEnrollment, StudentExit

from .models import Exam, ExamResult, ExamSubject, GradingScale, Mark, TeacherRanking, WeeklyTest


def exams():
    return Exam.objects.select_related('academic_year')


def current_year():
    return AcademicYear.objects.filter(is_current=True).first()


def scheduled_subjects(exam=None):
    records = ExamSubject.objects.select_related('exam__academic_year', 'school_class', 'subject')
    return records if exam is None else records.filter(exam=exam)


def weekly_tests(staff=None):
    records = WeeklyTest.objects.select_related('academic_year', 'school_class', 'section', 'subject', 'staff', 'exam')
    return records if staff is None else records.filter(staff=staff)


def scheduled_sections(schedule, staff=None):
    sections = Section.objects.filter(school_class=schedule.school_class)
    slots = weekly_tests().filter(exam=schedule.exam, subject=schedule.subject, school_class=schedule.school_class)
    if slots.exists():
        sections = sections.filter(pk__in=slots.values('section_id'))
    if staff is not None:
        assigned = assignment_records(staff=staff, year=schedule.exam.academic_year).filter(
            school_class=schedule.school_class, subject=schedule.subject,
        )
        sections = sections.filter(pk__in=assigned.values('section_id'))
    return sections.order_by('section_name', 'pk')


def assigned_schedules(staff):
    assigned = TeacherAssignment.objects.filter(
        staff=staff, academic_year_id=OuterRef('exam__academic_year_id'), school_class_id=OuterRef('school_class_id'),
        subject_id=OuterRef('subject_id'),
    )
    return scheduled_subjects().filter(Exists(assigned), exam__is_active=True).order_by('-exam__start_date', 'exam_date', 'pk')


def student_roster(exam, school_class, section=None):
    left_before_exam = StudentExit.objects.filter(student_id=OuterRef('student_id'), exit_date__lt=exam.start_date)
    records = StudentEnrollment.objects.select_related('student', 'school_class', 'section', 'academic_year').filter(
        academic_year=exam.academic_year, school_class=school_class, student__admission_date__lte=exam.end_date,
    ).exclude(student__status=Student.Status.DRAFT).filter(Q(student__status=Student.Status.ACTIVE) | ~Exists(left_before_exam))
    if section is not None:
        records = records.filter(section=section)
    return records.order_by('roll_no', 'pk')


def marks_for_schedule(schedule, section):
    return Mark.objects.filter(exam=schedule.exam, subject=schedule.subject, enrollment__section=section,
                               enrollment__school_class=schedule.school_class)


def enrollments_for_marks(exam, ids):
    return StudentEnrollment.objects.filter(pk__in=ids, academic_year=exam.academic_year).exclude(
        student__status=Student.Status.DRAFT,
    ).select_related('school_class', 'section')


def mark_values(exam):
    return Mark.objects.filter(exam=exam).values(
        'enrollment_id', 'enrollment__school_class_id', 'enrollment__section_id', 'subject_id',
        'obtained_marks', 'is_absent',
    )


def schedule_values(exam):
    return scheduled_subjects(exam).values('school_class_id', 'subject_id', 'total_marks', 'pass_marks')


def grading_scales():
    return GradingScale.objects.all()


def results():
    return ExamResult.objects.filter(exam__is_locked=True).select_related(
        'exam', 'enrollment__student', 'enrollment__school_class', 'enrollment__section',
    )


def result_subjects(result):
    scores = Mark.objects.filter(exam=result.exam, enrollment=result.enrollment)
    schedules = scheduled_subjects(result.exam).filter(school_class=result.enrollment.school_class)
    slots = weekly_tests().filter(exam=result.exam, school_class=result.enrollment.school_class)
    schedules = schedules.exclude(
        Q(subject_id__in=slots.values('subject_id'))
        & ~Q(subject_id__in=slots.filter(section=result.enrollment.section).values('subject_id')),
    )
    by_subject = {mark.subject_id: mark for mark in scores}
    return [(schedule, by_subject.get(schedule.subject_id)) for schedule in schedules]


def student_latest_result(student):
    records = results().filter(enrollment__student=student).order_by('-exam__end_date', '-exam_id')
    return records.exclude(exam__exam_type=Exam.Type.WEEKLY).first() or records.first()


def leaderboard_values(filters):
    start, end = filters['week_start'], filters['week_end']
    records = Mark.objects.filter(exam__exam_type=Exam.Type.WEEKLY, exam__is_active=True,
                                  exam__start_date__range=(start, end))
    for filter_name, lookup in (
        ('academic_year', 'exam__academic_year'), ('school_class', 'enrollment__school_class'),
        ('section', 'enrollment__section'), ('subject', 'subject'),
    ):
        if filters.get(filter_name):
            records = records.filter(**{lookup: filters[filter_name]})
    return records.values('exam_id', 'enrollment_id', 'subject_id', 'obtained_marks', 'is_absent',
                          'enrollment__school_class_id', 'enrollment__student__registration_no',
                          'enrollment__student__first_name', 'enrollment__student__last_name')


def leaderboard_schedules(exam_ids):
    return ExamSubject.objects.filter(exam_id__in=exam_ids).values('exam_id', 'school_class_id', 'subject_id', 'total_marks')


def weekly_assignments(year, start, end):
    return assignment_records(year=year).filter(
        staff__is_active=True, staff__staff_type=Staff.Type.TEACHER, staff__join_date__lte=end,
        school_class__is_active=True, section__is_active=True, subject__is_active=True,
    ).filter(Q(staff__leave_date__isnull=True) | Q(staff__leave_date__gte=start)).order_by('pk')


def with_mark_sheets(records):
    schedules = ExamSubject.objects.filter(
        exam_id=OuterRef('exam_id'), school_class_id=OuterRef('school_class_id'), subject_id=OuterRef('subject_id'),
    ).order_by()
    return records.annotate(mark_sheet_id=Subquery(schedules.values('pk')[:1]))


def holiday_dates(start, end):
    return set(holidays().filter(holiday_date__range=(start, end)).values_list('holiday_date', flat=True))


def teachers_for_month(start, end):
    return Staff.objects.filter(staff_type=Staff.Type.TEACHER, join_date__lte=end).filter(
        Q(is_active=True, leave_date__isnull=True) | Q(leave_date__gte=start),
    ).order_by('full_name', 'pk')


def attendance_totals(staff_ids, working_days):
    matches = attendance_records().filter(
        staff_id__in=staff_ids, attendance_date__in=working_days,
        status__in=(StaffAttendance.Status.PRESENT, StaffAttendance.Status.LATE),
    ).order_by()
    return {row['staff_id']: row for row in matches.values('staff_id').annotate(
        hours=Sum('hours_worked', default=Decimal('0.00')), days=Count('pk'),
    )}


def weekly_test_totals(staff_ids, start, end):
    return {row['staff_id']: row for row in weekly_tests().filter(
        staff_id__in=staff_ids, due_date__range=(start, end),
    ).order_by().values('staff_id').annotate(
        due=Count('pk'), done=Count('pk', filter=Q(status=WeeklyTest.Status.DONE)),
    )}


def teacher_rankings(month):
    return TeacherRanking.objects.filter(month=month.replace(day=1)).select_related('staff')
