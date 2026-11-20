from calendar import monthrange
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accounts.audit import record_event, snapshot
from accounts.models import SystemSettings
from finance.exceptions import FinanceError, InvalidPaymentAmount
from finance.models import CashTransaction
from finance.money import MAX_AMOUNT, ZERO, quantize
from finance.services import (
    cancellation_reason, checked_amount, payment_account, post_ledger, require_admin, reverse_ledger, seed_finance,
)
from students.models import Student

from .models import DocumentSequence, FeeHead, FeeStructure, Receipt, ReceiptItem, StudentConcession, StudentFee
from .selectors import (
    admission_enrollment, admission_invoice_exists, admission_plan, billed_admission_heads, current_year, document_charges,
    dues_total, fee_structures, matching_concessions, monthly_enrollments, paid_amount, prior_card_charge,
)


ADMISSION_HEADS = (
    ('admission_fee', 'Admission Fee'), ('tuition_fee', 'Tuition Fee'),
    ('card_fee', 'Student Card'), ('exam_fee', 'Exam Fee'),
)
STANDARD_HEADS = {
    'Fine': (False, True), 'Student Card': (False, True), 'Certificate': (False, True),
    'Tuition Fee': (True, False), 'Exam Fee': (False, False), 'Admission Fee': (False, False),
}
INVOICE_FIELDS = ('enrollment_id', 'fee_head_id', 'month_year', 'gross_amount', 'discount_amount',
                  'net_amount', 'due_date', 'source', 'source_ref_id')
DOCUMENT_CHARGES = {
    'StudentCard': (1, 'Student Card', 'CardFee', Decimal('100.00')),
    'Bonafide': (2, 'Certificate', 'CertificateFee', Decimal('200.00')),
    'Character': (3, 'Certificate', 'CertificateFee', Decimal('200.00')),
    'Transfer': (4, 'Certificate', 'CertificateFee', Decimal('200.00')),
}
DOCUMENT_REFERENCE_BLOCK = 100000


def lock_fee_generation():
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [41268, 4])


def student_dues(student_id):
    return quantize(dues_total(student_id))


def invoice_balance(fee):
    if fee.is_cancelled:
        return ZERO
    if hasattr(fee, 'balance'):
        return quantize(fee.balance)
    return quantize(fee.net_amount - paid_amount(fee))


def invoice_status(fee, today):
    if fee.is_cancelled:
        return 'Cancelled'
    balance = invoice_balance(fee)
    if balance == ZERO:
        return 'Paid'
    if balance < fee.net_amount:
        return 'Partial'
    return 'Overdue' if fee.due_date < today else 'Pending'


def apply_concessions(enrollment, fee_head, month, gross):
    total = sum((
        gross * rule.discount_value / Decimal('100') if rule.discount_type == StudentConcession.Type.PERCENT
        else rule.discount_value for rule in matching_concessions(enrollment, fee_head, month.replace(day=1))
    ), ZERO)
    return min(gross, quantize(total))


def ensure_standard_heads(actor=None):
    with transaction.atomic():
        lock_fee_generation()
        heads = {}
        for name, (recurring, system) in STANDARD_HEADS.items():
            head, created = FeeHead.objects.get_or_create(
                name=name, defaults={'is_recurring': recurring, 'is_system_head': system},
            )
            if created:
                record_event(actor, 'Create', head, after=snapshot(head, ('name', 'is_recurring', 'is_system_head')))
            heads[name] = head
        return heads


def create_invoice(enrollment, head, month, gross, discount, due_date, source, actor, source_ref_id=None):
    with transaction.atomic():
        invoice, created = StudentFee.objects.get_or_create(
            enrollment=enrollment, fee_head=head, month_year=month, source=source, source_ref_id=source_ref_id,
            defaults={'gross_amount': gross, 'discount_amount': discount, 'net_amount': gross - discount,
                      'due_date': due_date},
        )
        if created:
            record_event(actor, 'Create', invoice, after=snapshot(invoice, INVOICE_FIELDS))
        return invoice, created


def generate_admission_invoices(student, user, enrollment=None, plan=None):
    if user is not None:
        require_admin(user)
    with transaction.atomic():
        lock_fee_generation()
        if student.status == Student.Status.DRAFT or not student.admission_date:
            return 0
        plan = plan or admission_plan(student.pk)
        if not plan or admission_invoice_exists(plan.pk):
            return 0
        enrollment = enrollment or admission_enrollment(student)
        if not enrollment:
            return 0
        heads = ensure_standard_heads(user)
        month = student.admission_date.replace(day=1)
        remaining_concession = plan.concession_amount
        count = 0
        for field, name in ADMISSION_HEADS:
            gross = getattr(plan, field)
            if not gross:
                continue
            discount = min(remaining_concession, gross)
            remaining_concession -= discount
            _, created = create_invoice(enrollment, heads[name], month, gross, discount, student.admission_date,
                                        StudentFee.Source.ADMISSION, user, source_ref_id=plan.pk)
            count += int(created)
        return count


def generate_monthly_invoices(month, user=None):
    if user is not None:
        require_admin(user)
    with transaction.atomic():
        lock_fee_generation()
        month = month.replace(day=1)
        year = current_year()
        last_day = month.replace(day=monthrange(month.year, month.month)[1])
        if not year or last_day < year.start_date or month > year.end_date:
            raise FinanceError('Choose a month in the current academic year.', 'month')
        by_class = defaultdict(list)
        for structure in fee_structures().filter(academic_year=year, fee_head__is_recurring=True):
            by_class[structure.school_class_id].append(structure)
        count = 0
        for enrollment in monthly_enrollments(year, last_day):
            student = enrollment.student
            if month <= student.admission_date <= last_day:
                count += generate_admission_invoices(student, user)
            already_charged = set(billed_admission_heads(enrollment, month))
            for structure in by_class[enrollment.school_class_id]:
                if structure.fee_head_id in already_charged:
                    continue
                discount = apply_concessions(enrollment, structure.fee_head, month, structure.amount)
                due = month.replace(day=min(structure.due_day, last_day.day))
                _, created = create_invoice(enrollment, structure.fee_head, month, structure.amount, discount, due,
                                            StudentFee.Source.REGULAR, user)
                count += int(created)
        return count


def add_manual_invoice(enrollment, fee_head, gross_amount, due_date, user):
    require_admin(user)
    with transaction.atomic():
        lock_fee_generation()
        gross = checked_amount(gross_amount, field='gross_amount')
        month = due_date.replace(day=1)
        discount = apply_concessions(enrollment, fee_head, month, gross)
        fee, created = create_invoice(enrollment, fee_head, month, gross, discount, due_date,
                                      StudentFee.Source.MANUAL, user)
        if not created:
            raise FinanceError('A manual invoice for this fee head and month already exists.', 'fee_head')
        return fee


def configured_document_fee(doc_type):
    _, _, key, fallback = DOCUMENT_CHARGES[doc_type]
    raw = SystemSettings.objects.filter(pk=key).values_list('setting_value', flat=True).first()
    try:
        value = Decimal(raw) if raw is not None else fallback
        if value.is_finite() and ZERO <= value <= MAX_AMOUNT:
            return quantize(value)
    except InvalidOperation:
        pass
    return fallback


def get_or_create_document_invoice(enrollment, doc_type, date, user):
    require_admin(user)
    with transaction.atomic():
        lock_fee_generation()
        code, name, _, _ = DOCUMENT_CHARGES[doc_type]
        lower_ref = code * DOCUMENT_REFERENCE_BLOCK
        upper_ref = lower_ref + DOCUMENT_REFERENCE_BLOCK
        charges = document_charges(enrollment, name, lower_ref, upper_ref)
        existing = charges.filter(is_cancelled=False).first()
        if existing:
            return existing
        if doc_type == 'StudentCard' and (prior := prior_card_charge(enrollment)):
            return prior
        amount = configured_document_fee(doc_type)
        if amount == ZERO:
            return None
        latest = charges.values_list('source_ref_id', flat=True).first()
        reference = latest + 1 if latest is not None else lower_ref
        if reference >= upper_ref:
            raise FinanceError('The charge history is full for this document and enrollment.')
        head = ensure_standard_heads(user)[name]
        invoice, _ = create_invoice(enrollment, head, date.replace(day=1), amount, ZERO, date,
                                    StudentFee.Source.DOCUMENT, user, source_ref_id=reference)
        return invoice


def create_fine_invoice(case, user):
    require_admin(user)
    with transaction.atomic():
        amount = checked_amount(case.fine_amount, allow_zero=True)
        if amount == ZERO:
            return None
        Student.objects.select_for_update(no_key=True).get(pk=case.enrollment.student_id)
        head = ensure_standard_heads(user)['Fine']
        invoice, _ = create_invoice(case.enrollment, head, case.case_date.replace(day=1), amount, ZERO, case.case_date,
                                    StudentFee.Source.FINE, user, source_ref_id=case.pk)
        return invoice


def cancel_invoice(fee, reason, user):
    require_admin(user)
    with transaction.atomic():
        reason = cancellation_reason(reason)
        Student.objects.select_for_update(no_key=True).get(pk=fee.enrollment.student_id)
        fee = StudentFee.objects.select_for_update().get(pk=fee.pk)
        if fee.is_cancelled:
            raise FinanceError('This invoice is already cancelled.')
        if paid_amount(fee) > ZERO:
            raise FinanceError('Cancel the receipts applied to this invoice before cancelling it.')
        fee.is_cancelled, fee.cancel_reason = True, reason
        fee.save(update_fields=['is_cancelled', 'cancel_reason'])
        record_event(user, 'Update', fee, before={'is_cancelled': False},
                     after={'is_cancelled': True, 'cancel_reason': reason})
        return fee


def next_receipt_number(date):
    with transaction.atomic():
        sequence, _ = DocumentSequence.objects.select_for_update().get_or_create(name=f'receipt-{date.year}')
        sequence.last_value += 1
        sequence.save(update_fields=['last_value'])
        return f'R-{date.year}-{sequence.last_value:05d}'


def create_receipt(student, items, mode, bank_account, user, remarks=''):
    require_admin(user)
    with transaction.atomic():
        student = Student.objects.select_for_update(no_key=True).get(pk=student.pk)
        if student.status == Student.Status.DRAFT:
            raise FinanceError('Choose an admitted student.')
        amounts = {}
        for fee, amount in items:
            if fee.pk in amounts:
                raise InvalidPaymentAmount('Select each invoice only once.')
            amounts[fee.pk] = checked_amount(amount)
        if not amounts:
            raise InvalidPaymentAmount('Select at least one invoice and enter an amount.')
        invoices = list(StudentFee.objects.select_for_update(of=('self',)).filter(
            pk__in=amounts, enrollment__student=student, is_cancelled=False,
        ).select_related('fee_head').order_by('pk'))
        if len(invoices) != len(amounts):
            raise InvalidPaymentAmount('An invoice is unavailable or belongs to another student.')
        for fee in invoices:
            if amounts[fee.pk] > invoice_balance(fee):
                raise InvalidPaymentAmount(f'The payment for {fee} exceeds its remaining balance.', f'amount_{fee.pk}')
        total = checked_amount(sum(amounts.values(), ZERO))
        remaining = checked_amount(student_dues(student.pk) - total, allow_zero=True)
        account = payment_account(mode, bank_account)
        date = timezone.localdate()
        receipt = Receipt.objects.create(
            receipt_no=next_receipt_number(date), student=student, receipt_date=date, total_amount=total,
            remaining_balance=remaining, payment_mode=mode, bank_account=account, received_by=user, remarks=remarks,
        )
        ReceiptItem.objects.bulk_create([
            ReceiptItem(receipt=receipt, student_fee=fee, amount_paid=amounts[fee.pk]) for fee in invoices
        ])
        post_ledger(date=date, direction=CashTransaction.Direction.IN, amount=total, bank_account=account,
                    source=CashTransaction.Source.RECEIPT, source_id=receipt.pk,
                    description=f'{receipt.receipt_no} · {student.full_name}', user=user)
        record_event(user, 'Create', receipt, after={**snapshot(receipt, (
            'receipt_no', 'student_id', 'total_amount', 'remaining_balance', 'payment_mode', 'bank_account_id',
        )), 'items': amounts})
        return receipt


def cancel_receipt(receipt, reason, user):
    require_admin(user)
    with transaction.atomic():
        reason = cancellation_reason(reason)
        Student.objects.select_for_update(no_key=True).get(pk=receipt.student_id)
        receipt = Receipt.objects.select_for_update().get(pk=receipt.pk)
        if receipt.is_cancelled:
            raise FinanceError('This receipt is already cancelled.')
        reverse_ledger(CashTransaction.Source.RECEIPT, receipt, reason, user)
        receipt.is_cancelled, receipt.cancelled_by, receipt.cancel_reason = True, user, reason
        receipt.save(update_fields=['is_cancelled', 'cancelled_by', 'cancel_reason'])
        record_event(user, 'Update', receipt, before={'is_cancelled': False},
                     after={'is_cancelled': True, 'cancel_reason': reason})
        return receipt


def save_fee_setup(model, data, user, pk=None):
    require_admin(user)
    fields = {
        FeeHead: ('name', 'is_recurring'), FeeStructure: ('academic_year', 'school_class', 'fee_head', 'amount', 'due_day'),
        StudentConcession: ('enrollment', 'fee_head', 'discount_type', 'discount_value', 'reason', 'from_month', 'to_month'),
    }[model]
    audit_fields = tuple(model._meta.get_field(field).attname for field in fields)
    try:
        with transaction.atomic():
            lock_fee_generation()
            record = model.objects.select_for_update().get(pk=pk) if pk is not None else model()
            before = snapshot(record, audit_fields) if pk is not None else None
            for field in fields:
                setattr(record, field, data[field])
            if model is FeeHead:
                if ' '.join(record.name.lower().split()) in {'transport', 'transport fee', 'transport fees'}:
                    raise FinanceError('Transport is outside the school fee setup.', 'name')
                if before and before['name'] in STANDARD_HEADS and record.name != before['name']:
                    raise FinanceError('This standard fee head keeps its original name.', 'name')
                existing = FeeHead.objects.filter(name__iexact=record.name).exclude(pk=pk)
                if existing.exists():
                    raise FinanceError('A fee head already uses that name.', 'name')
                if record.is_system_head and record.is_recurring:
                    raise FinanceError('System fee heads are charged individually.', 'is_recurring')
            if model is StudentConcession:
                record.approved_by = user
            record.save()
            after = snapshot(record, audit_fields)
            if model is StudentConcession:
                after['approved_by_id'] = user.pk
            record_event(user, 'Update' if before else 'Create', record, before=before, after=after)
            return record
    except IntegrityError as error:
        raise FinanceError('This fee configuration already exists or contains conflicting values.') from error


def seed_phase4(*, include_demo=True, actor=None):
    with transaction.atomic():
        ensure_standard_heads(actor)
        seed_finance(actor, include_demo=include_demo)
