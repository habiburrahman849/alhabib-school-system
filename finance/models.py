from django.conf import settings
from django.db import models
from django.db.models import F, Q

from .money import ZERO, money_field
from .records import CancellableRecord, RetainedRecord


class PaymentMode(models.TextChoices):
    CASH = 'Cash'
    BANK = 'Bank'
    ONLINE = 'Online'


class BankAccount(models.Model):
    bank_name = models.CharField(max_length=100)
    account_title = models.CharField(max_length=120)
    account_no = models.CharField(max_length=60, unique=True)
    opening_balance = money_field(default=ZERO)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ('bank_name', 'account_title', 'pk')

    def __str__(self):
        return f'{self.bank_name} · {self.account_title} · {self.account_no}'


class CashTransaction(RetainedRecord):
    class Direction(models.TextChoices):
        IN = 'In'
        OUT = 'Out'

    class Mode(models.TextChoices):
        CASH = 'Cash'
        BANK = 'Bank'

    class Source(models.TextChoices):
        RECEIPT = 'Receipt'
        EXPENSE = 'Expense'
        SALARY = 'Salary'
        OPENING = 'Opening'
        TRANSFER = 'Transfer'

    txn_date = models.DateField(db_index=True)
    direction = models.CharField(max_length=3, choices=Direction)
    amount = money_field()
    mode = models.CharField(max_length=4, choices=Mode)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, null=True, blank=True)
    source_type = models.CharField(max_length=8, choices=Source)
    source_id = models.IntegerField()
    is_reversal = models.BooleanField(default=False)
    description = models.TextField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-txn_date', '-pk')
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name='finance_ledger_amount_positive'),
            models.CheckConstraint(
                condition=Q(mode='Cash', bank_account__isnull=True) | Q(mode='Bank', bank_account__isnull=False),
                name='finance_ledger_account_matches_mode',
            ),
            models.UniqueConstraint(
                fields=('source_type', 'source_id', 'is_reversal'),
                condition=Q(source_type__in=('Receipt', 'Expense', 'Salary')),
                name='finance_one_ledger_entry_per_source_and_reversal',
            ),
        ]


class ExpenseCategory(models.Model):
    name = models.CharField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ('name',)
        verbose_name_plural = 'expense categories'

    def __str__(self):
        return self.name


class Expense(CancellableRecord):
    expense_date = models.DateField(db_index=True)
    category = models.ForeignKey(ExpenseCategory, on_delete=models.PROTECT)
    amount = money_field()
    description = models.TextField()
    paid_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    payment_mode = models.CharField(max_length=6, choices=PaymentMode)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, null=True, blank=True)
    voucher_no = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ('-expense_date', '-pk')
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name='finance_expense_amount_positive')]


class SalaryPayment(CancellableRecord):
    class Status(models.TextChoices):
        PAID = 'Paid'

    staff = models.ForeignKey('staff.Staff', on_delete=models.PROTECT)
    month = models.DateField()
    basic_salary = money_field()
    allowances = money_field()
    deductions = money_field(default=ZERO)
    net_salary = money_field()
    payment_date = models.DateField(db_index=True)
    payment_mode = models.CharField(max_length=6, choices=PaymentMode)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, null=True, blank=True)
    status = models.CharField(max_length=4, choices=Status, default=Status.PAID)

    class Meta:
        ordering = ('-month', '-pk')
        unique_together = ('staff', 'month')
        constraints = [
            models.CheckConstraint(condition=Q(month__day=1), name='finance_salary_month_first'),
            models.CheckConstraint(
                condition=Q(basic_salary__gte=0, allowances__gte=0, deductions__gte=0, net_salary__gt=0)
                & Q(net_salary=F('basic_salary') + F('allowances') - F('deductions')),
                name='finance_salary_amounts_consistent',
            ),
        ]
