from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse

from accounts.models import AuditLog
from fees.models import FeeHead
from staff.models import Staff

from .exceptions import DuplicateSalaryError
from .models import BankAccount, CashTransaction, Expense, ExpenseCategory, SalaryPayment
from .selectors import ledger_summary
from .services import cancel_outgoing, pay_salary, record_expense


class FinanceWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('accountant')
        cls.staff = Staff.objects.create(full_name='Amina Teacher', staff_type='Teacher', cnic='12345-2222222-1',
                                         phone='03001234567', join_date=date(2026, 3, 1),
                                         basic_salary=Decimal('2000.40'), allowances=Decimal('400.10'))
        cls.category = ExpenseCategory.objects.create(name='Office')
        cls.bank = BankAccount.objects.create(bank_name='Test Bank', account_title='School', account_no='11111',
                                              opening_balance=Decimal('5000.00'))
        cls.date = date(2026, 11, 10)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_ledger_cash_bank_expenses_payroll_and_balanced_trial(self):
        for mode, bank, amount, pk in [('Cash', None, '1000.20', 1), ('Bank', self.bank, '600.30', 2)]:
            CashTransaction.objects.create(txn_date=self.date, direction='In', amount=Decimal(amount), mode=mode,
                                           bank_account=bank, source_type='Opening', source_id=pk, created_by=self.admin)
        response = self.client.post(reverse('finance:add_expense'), {
            'expense_date': self.date.isoformat(), 'category': self.category.pk, 'amount': '200.15',
            'description': 'Printer paper', 'payment_mode': 'Cash',
        })
        self.assertRedirects(response, reverse('finance:expenses'))
        expense = Expense.objects.get()
        payroll = pay_salary(self.staff, self.date, self.date, 'Online', self.bank, self.admin, deductions='100.25')
        self.assertEqual(payroll.basic_salary, Decimal('2000.40'))
        self.assertEqual(payroll.allowances, Decimal('400.10'))
        self.assertEqual(payroll.net_salary, Decimal('2300.25'))
        self.assertEqual(payroll.month, date(2026, 11, 1))
        with self.assertRaises(DuplicateSalaryError):
            pay_salary(self.staff, self.date.replace(day=20), self.date, 'Cash', None, self.admin)
        summary = ledger_summary()
        self.assertEqual(summary['cash_in_hand'], Decimal('800.05'))
        self.assertEqual(summary['banks'][0].balance, Decimal('3300.05'))
        self.assertEqual(summary['total_balance'], Decimal('4100.10'))
        self.assertEqual(summary['trial_debits'], summary['trial_credits'])
        self.assertContains(self.client.get(reverse('finance:ledger')), 'Trial Balance')
        self.assertContains(self.client.get(reverse('finance:pay_salary')), 'salary-options')
        cancel_outgoing(expense, 'Duplicate voucher', self.admin)
        cancel_outgoing(payroll, 'Returned bank payout', self.admin)
        self.assertEqual(ledger_summary()['cash_in_hand'], Decimal('1000.20'))
        self.assertEqual(ledger_summary()['banks'][0].balance, Decimal('5600.30'))
        self.assertEqual(CashTransaction.objects.filter(is_reversal=True).count(), 2)
        for table in ('finance_expense', 'finance_salarypayment'):
            self.assertEqual(AuditLog.objects.filter(table_name=table).count(), 2)
        with self.assertRaises(ProtectedError):
            SalaryPayment.objects.all().delete()

    def test_bank_opening_balance_locked_after_payment_and_expense_requires_account(self):
        invalid = self.client.post(reverse('finance:add_expense'), {
            'expense_date': self.date.isoformat(), 'category': self.category.pk, 'amount': '50.00',
            'description': 'Receipt', 'payment_mode': 'Online',
        })
        self.assertContains(invalid, 'Select an active bank account')
        self.assertFalse(CashTransaction.objects.exists())
        record_expense(self.date, self.category, '50.00', 'Receipt', 'Bank', self.bank, self.admin)
        changed = self.client.post(reverse('finance:edit_option', args=['banks', self.bank.pk]), {
            'bank_name': self.bank.bank_name, 'account_title': 'School', 'account_no': '11111',
            'opening_balance': '6000.00', 'is_active': True,
        })
        self.assertContains(changed, 'cannot be changed after the first transaction')
        self.assertEqual(ledger_summary()['banks'][0].balance, Decimal('4950.00'))

    def test_phase4_seed_idempotent_and_retain_system_heads(self):
        call_command('seed_phase4', defaults_only=True, stdout=StringIO())
        self.assertFalse(BankAccount.objects.filter(account_no='DEMO-0001').exists())
        call_command('seed_phase4', stdout=StringIO())
        call_command('seed_phase4', stdout=StringIO())
        self.assertEqual(BankAccount.objects.filter(account_no='DEMO-0001', is_active=False).count(), 1)
        self.assertEqual(FeeHead.objects.filter(is_system_head=True).count(), 3)
        self.assertFalse(FeeHead.objects.filter(name__icontains='Transport').exists())
        self.assertEqual(ExpenseCategory.objects.filter(name='Stationery').count(), 1)
        with self.assertRaises(ProtectedError):
            FeeHead.objects.get(name='Fine').delete()
