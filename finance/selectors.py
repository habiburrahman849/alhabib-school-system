from collections import defaultdict

from django.db.models import Sum

from staff.models import Staff

from .models import BankAccount, CashTransaction, Expense, ExpenseCategory, SalaryPayment
from .money import ZERO


def bank_accounts(active_only=False):
    accounts = BankAccount.objects.all()
    return accounts.filter(is_active=True) if active_only else accounts


def expense_categories(active_only=False):
    categories = ExpenseCategory.objects.all()
    return categories.filter(is_active=True) if active_only else categories


def ledger_entries():
    return CashTransaction.objects.select_related('bank_account', 'created_by')


def expenses():
    return Expense.objects.select_related('category', 'bank_account', 'paid_by')


def salaries():
    return SalaryPayment.objects.select_related('staff', 'bank_account')


def payroll_staff():
    return Staff.objects.exclude(status=Staff.Status.DRAFT)


def ledger_summary():
    totals = defaultdict(lambda: ZERO)
    movements = defaultdict(lambda: ZERO)
    counterpart = defaultdict(lambda: ZERO)
    grouped = CashTransaction.objects.order_by().values('bank_account_id', 'source_type', 'direction').annotate(
        total=Sum('amount', default=ZERO),
    )
    for row in grouped:
        amount, direction = row['total'], row['direction']
        signed = amount if direction == CashTransaction.Direction.IN else -amount
        totals[direction] += amount
        movements[row['bank_account_id']] += signed
        counterpart[row['source_type']] -= signed
    banks = list(bank_accounts())
    for bank in banks:
        bank.balance = bank.opening_balance + movements[bank.pk]
    cash = movements[None]
    opening = sum((bank.opening_balance for bank in banks), ZERO)
    counterpart[CashTransaction.Source.OPENING] -= opening
    labels = {
        CashTransaction.Source.RECEIPT: 'Fee receipts', CashTransaction.Source.EXPENSE: 'School expenses',
        CashTransaction.Source.SALARY: 'Payroll expenses', CashTransaction.Source.OPENING: 'Opening equity',
        CashTransaction.Source.TRANSFER: 'Transfer clearing',
    }
    balances = [('Cash in hand', cash), *((f'{bank.bank_name} · {bank.account_title}', bank.balance) for bank in banks)]
    balances.extend((label, counterpart[source]) for source, label in labels.items() if counterpart[source])
    trial = [(label, max(value, ZERO), max(-value, ZERO)) for label, value in balances]
    incoming, outgoing = totals[CashTransaction.Direction.IN], totals[CashTransaction.Direction.OUT]
    movement = incoming - outgoing
    return {
        'cash_in_hand': cash, 'banks': banks, 'opening_balance': opening,
        'total_in': incoming, 'total_out': outgoing,
        'net_movement': movement, 'total_balance': opening + movement,
        'trial': trial, 'trial_debits': sum((row[1] for row in trial), ZERO),
        'trial_credits': sum((row[2] for row in trial), ZERO),
    }
