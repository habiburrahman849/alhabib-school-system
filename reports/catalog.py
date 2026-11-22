from decimal import Decimal

from django.db.models import Count, DecimalField, Exists, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from attendance.models import StaffAttendance
from exams.models import ExamResult, Mark
from fees.models import ReceiptItem, StudentFee
from finance.models import Expense
from staff.models import TeacherAssignment
from students.models import StudentEnrollment

from .registry import register


MONEY = DecimalField(max_digits=18, decimal_places=2)
ZERO = Value(Decimal('0.00'), output_field=MONEY)
ENROLLMENT = {'year': 'enrollment__academic_year_id', 'school_class': 'enrollment__school_class_id',
              'section': 'enrollment__section_id', 'student': 'enrollment__student_id'}
INVOICE = {**ENROLLMENT, 'fee_head': 'fee_head_id', 'start': 'month_year__gte', 'end': 'month_year__lte'}
COLLECTION = {**{key: 'student_fee__' + value for key, value in ENROLLMENT.items()},
              'fee_head': 'student_fee__fee_head_id', 'payment_mode': 'receipt__payment_mode',
              'start': 'receipt__receipt_date__gte', 'end': 'receipt__receipt_date__lte'}


def filtered(query, filters, mapping):
    for key, lookup in mapping.items():
        value = filters.get(key)
        if value not in (None, ''):
            query = query.filter(**{lookup: getattr(value, 'pk', value)})
    return query


def registry_filters(key):
    from .registry import registry
    return registry[key].filters


def invoices(filters):
    paid = ReceiptItem.objects.filter(student_fee_id=OuterRef('pk'), receipt__is_cancelled=False).order_by().values('student_fee_id').annotate(total=Sum('amount_paid')).values('total')
    query = StudentFee.objects.filter(is_cancelled=False).annotate(paid=Coalesce(Subquery(paid, output_field=MONEY), ZERO))
    return filtered(query, filters, INVOICE)


@register('fee_collection_by_month', 'Fee Collection by Month', COLLECTION, columns=('month', 'total_collected'))
def fee_collection_by_month(filters):
    query = filtered(ReceiptItem.objects.filter(receipt__is_cancelled=False, student_fee__is_cancelled=False), filters, COLLECTION)
    return query.order_by().annotate(month=TruncMonth('receipt__receipt_date')).values('month').annotate(total_collected=Sum('amount_paid')).order_by('month')


@register('target_vs_actual', 'Target vs Actual', INVOICE, columns=('month_year', 'target', 'actual', 'outstanding'))
def target_vs_actual(filters):
    return invoices(filters).order_by().values('month_year').annotate(target=Sum('net_amount'), actual=Sum('paid'), outstanding=Sum(F('net_amount') - F('paid'))).order_by('month_year')


@register('fee_defaulters', 'Fee Defaulters', INVOICE, columns=('enrollment__student__registration_no', 'enrollment__student__first_name', 'enrollment__student__last_name', 'target', 'paid_total', 'outstanding'))
def fee_defaulters(filters):
    return invoices(filters).filter(due_date__lte=timezone.localdate()).order_by().values('enrollment__student_id', 'enrollment__student__registration_no', 'enrollment__student__first_name', 'enrollment__student__last_name').annotate(target=Sum('net_amount'), paid_total=Sum('paid'), outstanding=Sum(F('net_amount') - F('paid'))).filter(outstanding__gt=0).order_by('enrollment__student__registration_no')


@register('daily_expense_pivot', 'Daily Expense Pivot Report', {'start': 'expense_date__gte', 'end': 'expense_date__lte', 'payment_mode': 'payment_mode'}, columns=('expense_date', 'category__name', 'total'))
def daily_expense_pivot(filters):
    return filtered(Expense.objects.filter(is_cancelled=False), filters, registry_filters('daily_expense_pivot')).order_by().values('expense_date', 'category__name').annotate(total=Sum('amount')).order_by('expense_date', 'category__name')


@register('staff_attendance_ranking', 'Staff Attendance & Hours Ranking', {'start': 'attendance_date__gte', 'end': 'attendance_date__lte', 'teacher': 'staff_id'}, columns=('staff__staff_code', 'staff__full_name', 'present_days', 'late_days', 'hours'))
def staff_attendance_ranking(filters):
    query = filtered(StaffAttendance.objects.all(), filters, registry_filters('staff_attendance_ranking'))
    return query.order_by().values('staff_id', 'staff__staff_code', 'staff__full_name').annotate(present_days=Count('pk', filter=Q(status='Present')), late_days=Count('pk', filter=Q(status='Late')), hours=Coalesce(Sum('hours_worked'), ZERO, output_field=MONEY)).order_by('-hours', '-present_days', 'staff__staff_code')


@register('class_strength', 'Class Strength & Left/Migrated Students Report', {'year': 'academic_year_id', 'school_class': 'school_class_id', 'section': 'section_id', 'student': 'student_id'}, columns=('academic_year__year_name', 'school_class__class_name', 'section__section_name', 'strength', 'left_count', 'migrated_count'))
def class_strength(filters):
    query = filtered(StudentEnrollment.objects.all(), filters, registry_filters('class_strength'))
    return query.order_by().values('academic_year_id', 'academic_year__year_name', 'school_class_id', 'school_class__class_name', 'section_id', 'section__section_name').annotate(strength=Count('pk', filter=Q(student__status='Active')), left_count=Count('pk', filter=Q(student__status='Left')), migrated_count=Count('pk', filter=Q(student__status='Migrated'))).order_by('academic_year__year_name', 'school_class__class_name', 'section__section_name')


@register('exam_results_summary', 'Exam Results & Pass % Summary', {**ENROLLMENT, 'exam': 'exam_id', 'subject': 'subject', 'teacher': 'teacher', 'start': 'exam__start_date__gte', 'end': 'exam__end_date__lte'}, columns=('exam__name', 'enrollment__school_class__class_name', 'enrollment__section__section_name', 'total', 'passed', 'pass_percent'))
def exam_results_summary(filters):
    mapping = {key: value for key, value in registry_filters('exam_results_summary').items() if key not in ('subject', 'teacher')}
    query = filtered(ExamResult.objects.all(), filters, mapping)
    if filters.get('subject'):
        query = query.filter(Exists(Mark.objects.filter(exam_id=OuterRef('exam_id'), enrollment_id=OuterRef('enrollment_id'), subject=filters['subject'])))
    if filters.get('teacher'):
        assignment = TeacherAssignment.objects.filter(staff=filters['teacher'], academic_year_id=OuterRef('enrollment__academic_year_id'), school_class_id=OuterRef('enrollment__school_class_id'), section_id=OuterRef('enrollment__section_id'))
        if filters.get('subject'):
            assignment = assignment.filter(subject=filters['subject'])
        query = query.filter(Exists(assignment))
    return query.order_by().values('exam_id', 'exam__name', 'enrollment__school_class_id', 'enrollment__school_class__class_name', 'enrollment__section_id', 'enrollment__section__section_name').annotate(total=Count('pk'), passed=Count('pk', filter=Q(result_status='Pass'))).annotate(pass_percent=100.0 * F('passed') / F('total')).order_by('exam__name', 'enrollment__school_class__class_name', 'enrollment__section__section_name')