from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.access import school_role
from accounts.audit import record_event, snapshot
from staff.models import Staff

from .exceptions import BankAccountRequired, DuplicateSalaryError, FinanceError, InvalidPaymentAmount
from .models import BankAccount, CashTransaction, Expense, ExpenseCategory, PaymentMode, SalaryPayment
from .money import MAX_AMOUNT, ZERO, quantize
from .selectors import ledger_entries, salaries


def require_admin(user):
    if not user or not user.is_authenticated or not user.is_active or school_role(user) != 'Admin':
        raise FinanceError('Only a school administrator can make this change.')


def checked_amount(value, *, field=None, allow_zero=False, allow_negative=False):
    try:
        if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
            raise InvalidOperation
        amount = Decimal(value)
        if not amount.is_finite() or abs(amount) > MAX_AMOUNT:
            raise InvalidOperation
        amount = quantize(amount)
    except (InvalidOperation, ValueError) as error:
        raise InvalidPaymentAmount('Enter a valid amount within the supported range.', field) from error
    if amount < ZERO and not allow_negative or amount == ZERO and not allow_zero:
        raise InvalidPaymentAmount('Enter a nonnegative amount.' if allow_zero else 'Enter an amount greater than zero.', field)
    return amount


def payment_account(mode, bank_account):
    if mode not in PaymentMode.values:
        raise FinanceError('Choose Cash, Bank, or Online.', 'payment_mode')
    if mode == PaymentMode.CASH:
        return None
    account = BankAccount.objects.select_for_update().filter(pk=getattr(bank_account, 'pk', None), is_active=True).first()
    if account is None:
        raise BankAccountRequired('Select an active bank account for Bank or Online payments.', 'bank_account')
    return account


def post_ledger(*, date, direction, amount, bank_account, source, source_id, description, user, reversal=False):
    with transaction.atomic():
        return CashTransaction.objects.create(
            txn_date=date, direction=direction, amount=amount, bank_account=bank_account,
            mode=CashTransaction.Mode.BANK if bank_account else CashTransaction.Mode.CASH,
            source_type=source, source_id=source_id, description=description, created_by=user, is_reversal=reversal,
        )


def cancellation_reason(reason):
    reason = (reason or '').strip()
    if not reason:
        raise FinanceError('Enter a reason for cancellation.', 'reason')
    return reason


def reverse_ledger(source, record, reason, user):
    with transaction.atomic():
        original = ledger_entries().filter(source_type=source, source_id=record.pk, is_reversal=False).first()
        if original is None:
            raise FinanceError('The original ledger entry is missing. Review this record before cancelling.')
        direction = CashTransaction.Direction.OUT if original.direction == CashTransaction.Direction.IN else CashTransaction.Direction.IN
        return post_ledger(
            date=timezone.localdate(), direction=direction, amount=original.amount,
            bank_account=original.bank_account, source=source, source_id=record.pk,
            description=f'Reversal of {original.description}. Reason: {reason}', user=user, reversal=True,
        )


def record_expense(expense_date, category, amount, description, payment_mode, bank_account, user, voucher_no=''):
    require_admin(user)
    with transaction.atomic():
        value = checked_amount(amount, field='amount')
        description = (description or '').strip()
        if not description:
            raise FinanceError('Enter an expense description.', 'description')
        category = ExpenseCategory.objects.select_for_update().filter(pk=category.pk, is_active=True).first()
        if not category:
            raise FinanceError('Choose an active expense category.', 'category')
        account = payment_account(payment_mode, bank_account)
        expense = Expense.objects.create(
            expense_date=expense_date, category=category, amount=value, description=description, paid_by=user,
            payment_mode=payment_mode, bank_account=account, voucher_no=voucher_no,
        )
        post_ledger(date=expense_date, direction=CashTransaction.Direction.OUT, amount=value, bank_account=account,
                    source=CashTransaction.Source.EXPENSE, source_id=expense.pk, description=description, user=user)
        record_event(user, 'Create', expense, after=snapshot(expense, ('amount', 'category_id', 'payment_mode', 'bank_account_id')))
        return expense


def pay_salary(staff, month, payment_date, payment_mode, bank_account, user, deductions=ZERO):
    require_admin(user)
    with transaction.atomic():
        month = month.replace(day=1)
        staff = Staff.objects.select_for_update().get(pk=staff.pk)
        if staff.status == Staff.Status.DRAFT:
            raise FinanceError('Choose a finalized staff record.', 'staff')
        if salaries().filter(staff=staff, month=month).exists():
            raise DuplicateSalaryError('A salary record already exists for this staff member and month.', 'month')
        deduction = checked_amount(deductions or ZERO, field='deductions', allow_zero=True)
        net = checked_amount(staff.basic_salary + staff.allowances - deduction, field='deductions')
        account = payment_account(payment_mode, bank_account)
        payment = SalaryPayment.objects.create(
            staff=staff, month=month, basic_salary=staff.basic_salary, allowances=staff.allowances,
            deductions=deduction, net_salary=net, payment_date=payment_date, payment_mode=payment_mode, bank_account=account,
        )
        post_ledger(date=payment_date, direction=CashTransaction.Direction.OUT, amount=net, bank_account=account,
                    source=CashTransaction.Source.SALARY, source_id=payment.pk,
                    description=f'Salary · {staff.full_name} · {month:%B %Y}', user=user)
        record_event(user, 'Create', payment, after=snapshot(payment, ('staff_id', 'month', 'net_salary', 'bank_account_id')))
        return payment


def cancel_outgoing(record, reason, user):
    require_admin(user)
    with transaction.atomic():
        reason = cancellation_reason(reason)
        model = type(record)
        source = {Expense: CashTransaction.Source.EXPENSE, SalaryPayment: CashTransaction.Source.SALARY}[model]
        record = model.objects.select_for_update().get(pk=record.pk)
        if record.is_cancelled:
            raise FinanceError('This record is already cancelled.')
        reverse_ledger(source, record, reason, user)
        record.is_cancelled, record.cancel_reason = True, reason
        record.save(update_fields=['is_cancelled', 'cancel_reason'])
        record_event(user, 'Update', record, before={'is_cancelled': False},
                     after={'is_cancelled': True, 'cancel_reason': reason})
        return record


def save_finance_setup(model, data, user, pk=None):
    require_admin(user)
    fields = {
        BankAccount: ('bank_name', 'account_title', 'account_no', 'opening_balance', 'is_active'),
        ExpenseCategory: ('name', 'is_active'),
    }[model]
    try:
        with transaction.atomic():
            record = model.objects.select_for_update().get(pk=pk) if pk is not None else model()
            before = snapshot(record, fields) if pk is not None else None
            if before and model is BankAccount and ledger_entries().filter(bank_account=record).exists():
                if data['opening_balance'] != record.opening_balance:
                    raise FinanceError('An opening balance cannot be changed after the first transaction.', 'opening_balance')
            for field in fields:
                setattr(record, field, data[field])
            record.save()
            record_event(user, 'Update' if before else 'Create', record, before=before, after=snapshot(record, fields))
            return record
    except IntegrityError as error:
        raise FinanceError('This account number or category is already in use.') from error


def seed_finance(actor=None, *, include_demo=True):
    with transaction.atomic():
        for name in ('Utilities', 'Stationery', 'Maintenance', 'Office Supplies', 'Other'):
            category, created = ExpenseCategory.objects.get_or_create(name=name)
            if created:
                record_event(actor, 'Create', category, after={'name': name})
        if include_demo:
            bank, created = BankAccount.objects.get_or_create(
                account_no='DEMO-0001', defaults={'bank_name': 'Sample Bank', 'account_title': 'School Demo Account',
                                                   'opening_balance': ZERO, 'is_active': False},
            )
            if created:
                record_event(actor, 'Create', bank, after={'account_no': bank.account_no, 'is_active': False})
