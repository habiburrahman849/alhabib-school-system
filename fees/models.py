from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.deletion import ProtectedError

from finance.models import PaymentMode
from finance.money import ZERO, money_field
from finance.records import CancellableRecord, RetainedRecord


class FeeHeadQuerySet(models.QuerySet):
    def delete(self):
        if self.filter(is_system_head=True).exists():
            raise ProtectedError('System fee heads must be retained.', self)
        return super().delete()


class FeeHead(models.Model):
    name = models.CharField(max_length=100, unique=True)
    is_recurring = models.BooleanField(default=False)
    is_system_head = models.BooleanField(default=False)
    objects = FeeHeadQuerySet.as_manager()

    class Meta:
        ordering = ('name',)

    def delete(self, using=None, keep_parents=False):
        if self.is_system_head:
            raise ProtectedError('System fee heads must be retained.', [self])
        return super().delete(using=using, keep_parents=keep_parents)

    def __str__(self):
        return self.name


class FeeStructure(models.Model):
    academic_year = models.ForeignKey('academics.AcademicYear', on_delete=models.PROTECT)
    school_class = models.ForeignKey('academics.SchoolClass', on_delete=models.PROTECT)
    fee_head = models.ForeignKey(FeeHead, on_delete=models.PROTECT)
    amount = money_field()
    due_day = models.PositiveIntegerField(default=10)

    class Meta:
        unique_together = ('academic_year', 'school_class', 'fee_head')
        constraints = [
            models.CheckConstraint(condition=Q(amount__gte=0), name='fees_structure_amount_valid'),
            models.CheckConstraint(condition=Q(due_day__gte=1, due_day__lte=31), name='fees_structure_due_day_valid'),
        ]


class StudentConcession(models.Model):
    class Type(models.TextChoices):
        PERCENT = 'Percent'
        FIXED = 'Fixed'

    enrollment = models.ForeignKey('students.StudentEnrollment', on_delete=models.PROTECT)
    fee_head = models.ForeignKey(FeeHead, on_delete=models.PROTECT, null=True, blank=True)
    discount_type = models.CharField(max_length=7, choices=Type)
    discount_value = money_field()
    reason = models.TextField()
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    from_month = models.DateField()
    to_month = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ('-from_month', '-pk')
        constraints = [
            models.CheckConstraint(
                condition=Q(from_month__day=1) & (Q(to_month__isnull=True) | Q(to_month__day=1, to_month__gte=F('from_month'))),
                name='fees_concession_months_valid',
            ),
            models.CheckConstraint(
                condition=Q(discount_value__gt=0) & (~Q(discount_type='Percent') | Q(discount_value__lte=100)),
                name='fees_concession_discount_valid',
            ),
        ]


class StudentFee(CancellableRecord):
    class Source(models.TextChoices):
        REGULAR = 'Regular'
        FINE = 'Fine'
        DOCUMENT = 'Document'
        MANUAL = 'Manual'
        ADMISSION = 'Admission'

    enrollment = models.ForeignKey('students.StudentEnrollment', on_delete=models.PROTECT)
    fee_head = models.ForeignKey(FeeHead, on_delete=models.PROTECT)
    month_year = models.DateField(db_index=True)
    gross_amount = money_field()
    discount_amount = money_field(default=ZERO)
    net_amount = money_field()
    due_date = models.DateField()
    source = models.CharField(max_length=9, choices=Source)
    source_ref_id = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ('due_date', 'pk')
        unique_together = ('enrollment', 'fee_head', 'month_year', 'source', 'source_ref_id')
        constraints = [
            models.UniqueConstraint(
                fields=('enrollment', 'fee_head', 'month_year', 'source'),
                condition=Q(source_ref_id__isnull=True), name='fees_invoice_unique_without_reference',
            ),
            models.CheckConstraint(condition=Q(month_year__day=1), name='fees_invoice_month_first'),
            models.CheckConstraint(
                condition=Q(gross_amount__gte=0, discount_amount__gte=0, net_amount__gte=0)
                & Q(net_amount=F('gross_amount') - F('discount_amount')),
                name='fees_invoice_amounts_consistent',
            ),
        ]

    def __str__(self):
        return f'{self.fee_head} · {self.month_year:%b %Y}'


class DocumentSequence(models.Model):
    name = models.CharField(max_length=30, primary_key=True)
    last_value = models.PositiveIntegerField(default=0)


class Receipt(CancellableRecord):
    receipt_no = models.CharField(max_length=30, unique=True)
    student = models.ForeignKey('students.Student', on_delete=models.PROTECT)
    receipt_date = models.DateField(db_index=True)
    total_amount = money_field()
    remaining_balance = money_field(default=ZERO)
    payment_mode = models.CharField(max_length=6, choices=PaymentMode)
    bank_account = models.ForeignKey('finance.BankAccount', on_delete=models.PROTECT, null=True, blank=True)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='received_receipts')
    remarks = models.TextField(blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True,
                                     related_name='cancelled_receipts')

    class Meta:
        ordering = ('-receipt_date', '-pk')
        constraints = [models.CheckConstraint(condition=Q(total_amount__gt=0), name='fees_receipt_amount_positive')]

    def __str__(self):
        return self.receipt_no


class ReceiptItem(RetainedRecord):
    receipt = models.ForeignKey(Receipt, on_delete=models.PROTECT, related_name='items')
    student_fee = models.ForeignKey(StudentFee, on_delete=models.PROTECT, related_name='receipt_items')
    amount_paid = money_field()

    class Meta:
        ordering = ('pk',)
        unique_together = ('receipt', 'student_fee')
        constraints = [models.CheckConstraint(condition=Q(amount_paid__gt=0), name='fees_receipt_item_amount_positive')]
