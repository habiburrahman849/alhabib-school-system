from decimal import Decimal, InvalidOperation

from django.db.models import Exists, OuterRef, Q

from academics.models import AcademicYear, SchoolClass, Section
from accounts.models import SystemSettings
from exams.models import Exam
from exams.selectors import results, weekly_tests
from fees.selectors import enrollments, students
from staff.models import TeacherAssignment
from staff.selectors import teacher_staff
from students.models import Student, StudentExit

from .models import DisciplineCase, DocumentLog, Promotion


def issue_students(search=''):
    return students(search)


def document_logs():
    return DocumentLog.objects.select_related('student', 'issued_by', 'overridden_by', 'fee_invoice', 'exam', 'enrollment')


def transfers_for(student):
    return document_logs().filter(student=student, document_type=DocumentLog.Type.TRANSFER)


def student_exits(student=None):
    records = StudentExit.objects.select_related('student', 'recorded_by', 'transfer_cert_log')
    return records if student is None else records.filter(student=student)


def record_enrollment(student, when):
    records = enrollments().filter(student=student).order_by('-academic_year__start_date', '-pk')
    return records.filter(academic_year__start_date__lte=when).first() or records.last()


def document_exam_options(student, *, include_results=False):
    placements = enrollments().filter(student=student, school_class__examsubject__exam_id=OuterRef('pk'),
                                     academic_year_id=OuterRef('academic_year_id'))
    matches = Q(Exists(placements))
    if include_results:
        matches |= Q(Exists(results().filter(exam_id=OuterRef('pk'), enrollment__student=student)))
    return Exam.objects.filter(matches).order_by('-start_date', '-pk')


def document_result(student, exam=None):
    records = results().filter(enrollment__student=student).order_by('-exam__end_date', '-exam_id')
    if exam is not None:
        return records.filter(exam=exam).first()
    return records.exclude(exam__exam_type=Exam.Type.WEEKLY).first() or records.first()


def slip_schedule(student, exam):
    enrollment = enrollments().filter(student=student, academic_year=exam.academic_year).first()
    if enrollment is None:
        return None, []
    subjects = exam.scheduled_subjects.filter(school_class=enrollment.school_class).select_related('subject')
    slots = weekly_tests().filter(exam=exam, school_class=enrollment.school_class)
    subjects = subjects.exclude(
        Q(subject_id__in=slots.values('subject_id'))
        & ~Q(subject_id__in=slots.filter(section=enrollment.section).values('subject_id')),
    )
    return enrollment, list(subjects)


def discipline_cases():
    return DisciplineCase.objects.select_related(
        'enrollment__student', 'enrollment__school_class', 'enrollment__section', 'reported_by', 'verified_by', 'fine_invoice',
    )


def discipline_enrollments(user, is_admin):
    records = enrollments()
    if is_admin:
        return records
    staff = teacher_staff(user)
    if not staff or not staff.is_active:
        return records.none()
    assignments = TeacherAssignment.objects.filter(
        staff=staff, academic_year_id=OuterRef('academic_year_id'), school_class_id=OuterRef('school_class_id'),
        section_id=OuterRef('section_id'),
    )
    return records.filter(Exists(assignments))


def teacher_reports_enrollment(user, enrollment):
    return discipline_enrollments(user, False).filter(pk=enrollment.pk).exists()


def final_exams(year=None):
    records = Exam.objects.filter(exam_type=Exam.Type.FINAL_TERM, is_locked=True).select_related('academic_year')
    return records if year is None else records.filter(academic_year=year)


def final_results(enrollment, exam=None):
    records = results().filter(enrollment=enrollment, exam__exam_type=Exam.Type.FINAL_TERM,
                               exam__academic_year_id=enrollment.academic_year_id).order_by('-exam__end_date', '-exam_id')
    return records.filter(exam=exam) if exam is not None else records


def promotion_minimum():
    raw = SystemSettings.objects.filter(pk='PromotionMinPercentage').values_list('setting_value', flat=True).first()
    try:
        value = Decimal(raw if raw is not None else '40')
        if value.is_finite() and 0 <= value <= 100:
            return value
    except InvalidOperation:
        pass
    return Decimal('40')


def next_year(year):
    return AcademicYear.objects.filter(start_date__gt=year.end_date).order_by('start_date', 'pk').first()


def next_class(school_class):
    return SchoolClass.objects.filter(is_active=True).filter(
        Q(display_order__gt=school_class.display_order) | Q(display_order=school_class.display_order, pk__gt=school_class.pk),
    ).order_by('display_order', 'pk').first()


def active_sections(school_class):
    return Section.objects.filter(school_class=school_class, is_active=True).order_by('section_name', 'pk')


def promotion_candidates(year, school_class):
    return enrollments().filter(academic_year=year, school_class=school_class, student__status=Student.Status.ACTIVE).exclude(
        result='Left',
    ).order_by('section__section_name', 'roll_no', 'pk')


def promotions():
    return Promotion.objects.select_related(
        'student', 'from_enrollment__academic_year', 'from_enrollment__school_class',
        'to_enrollment__academic_year', 'to_enrollment__school_class', 'to_enrollment__section', 'based_on_exam', 'approved_by',
    )
