from django.db.models import F, Q, Sum, Value
from django.db.models.functions import Concat

from academics.models import AcademicYear
from accounts.models import SystemSettings
from finance.money import ZERO
from students.models import AdmissionFeePlan, Student, StudentEnrollment, normalize_identity

from .models import FeeHead, FeeStructure, Receipt, StudentConcession, StudentFee


def students(search=''):
    records = Student.objects.exclude(status=Student.Status.DRAFT).select_related('guardian')
    if not search:
        return records
    filters = Q(registration_no__icontains=search) | Q(display_name__icontains=search)
    digits = normalize_identity(search)
    if digits.isascii() and digits.isdigit():
        filters |= Q(guardian__cnic__icontains=digits)
    return records.alias(display_name=Concat('first_name', Value(' '), 'last_name')).filter(filters)


def enrollments():
    return StudentEnrollment.objects.exclude(student__status=Student.Status.DRAFT).select_related(
        'student', 'academic_year', 'school_class', 'section',
    )


def monthly_enrollments(year, last_day):
    return enrollments().filter(academic_year=year, student__status=Student.Status.ACTIVE,
                                student__admission_date__lte=last_day).exclude(result=StudentEnrollment.Result.LEFT)


def current_year():
    return AcademicYear.objects.filter(is_current=True).first()


def fee_heads():
    return FeeHead.objects.all()


def fee_structures():
    return FeeStructure.objects.select_related('academic_year', 'school_class', 'fee_head').order_by(
        '-academic_year__start_date', 'school_class__display_order', 'fee_head__name', 'pk',
    )


def concessions():
    return StudentConcession.objects.select_related('enrollment__student', 'enrollment__academic_year',
                                                    'fee_head', 'approved_by')


def matching_concessions(enrollment, fee_head, month):
    return concessions().filter(enrollment=enrollment, from_month__lte=month).filter(
        Q(fee_head=fee_head) | Q(fee_head__isnull=True),
        Q(to_month__isnull=True) | Q(to_month__gte=month),
    )


def admission_plan(student_id):
    return AdmissionFeePlan.objects.filter(student_id=student_id).first()


def admission_enrollment(student):
    placements = enrollments().filter(student=student).order_by('academic_year__start_date', 'pk')
    return placements.filter(academic_year__start_date__lte=student.admission_date,
                             academic_year__end_date__gte=student.admission_date).first() or placements.first()


def invoices():
    return StudentFee.objects.select_related(
        'enrollment__student', 'enrollment__school_class', 'enrollment__section', 'fee_head',
    )


def admission_invoice_exists(plan_id):
    return StudentFee.objects.filter(source=StudentFee.Source.ADMISSION, source_ref_id=plan_id).exists()


def billed_admission_heads(enrollment, month):
    return StudentFee.objects.filter(enrollment=enrollment, month_year=month, source=StudentFee.Source.ADMISSION).values_list(
        'fee_head_id', flat=True,
    )


def with_balances(queryset):
    return queryset.annotate(
        paid=Sum('receipt_items__amount_paid', filter=Q(receipt_items__receipt__is_cancelled=False), default=ZERO),
    ).annotate(balance=F('net_amount') - F('paid'))


def paid_amount(fee):
    return fee.receipt_items.filter(receipt__is_cancelled=False).aggregate(value=Sum('amount_paid', default=ZERO))['value']


def document_charges(enrollment, head, lower_ref, upper_ref):
    return StudentFee.objects.filter(
        enrollment=enrollment, fee_head__name=head, source=StudentFee.Source.DOCUMENT,
        source_ref_id__gte=lower_ref, source_ref_id__lt=upper_ref,
    ).order_by('-source_ref_id')


def prior_card_charge(enrollment):
    return StudentFee.objects.filter(
        enrollment=enrollment, fee_head__name='Student Card', is_cancelled=False,
        source__in=(StudentFee.Source.ADMISSION, StudentFee.Source.MANUAL),
    ).order_by('pk').first()


def dues_total(student_id):
    rows = with_balances(StudentFee.objects.filter(enrollment__student_id=student_id, is_cancelled=False))
    return rows.aggregate(value=Sum('balance', default=ZERO))['value']


def outstanding_invoices(*, student_id=None, school_class=None, section=None, month=None, status=None, today):
    rows = with_balances(invoices().filter(is_cancelled=False)).filter(balance__gt=0)
    if student_id is not None:
        rows = rows.filter(enrollment__student_id=student_id)
    if school_class is not None:
        rows = rows.filter(enrollment__school_class=school_class)
    if section is not None:
        rows = rows.filter(enrollment__section=section)
    if month is not None:
        rows = rows.filter(month_year=month)
    if status == 'Partial':
        rows = rows.filter(paid__gt=0)
    elif status == 'Overdue':
        rows = rows.filter(paid=ZERO, due_date__lt=today)
    elif status == 'Pending':
        rows = rows.filter(paid=ZERO, due_date__gte=today)
    return rows.order_by('due_date', 'pk')


def receipts():
    return Receipt.objects.select_related('student', 'bank_account', 'received_by', 'cancelled_by')


def receipt_items(receipt):
    return receipt.items.select_related('student_fee__fee_head', 'student_fee__enrollment')


def school_letterhead():
    return dict(SystemSettings.objects.filter(pk__in=('SchoolName', 'Address', 'Phone'))
                .values_list('setting_key', 'setting_value'))
