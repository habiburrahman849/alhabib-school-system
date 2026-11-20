from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import AcademicYear, SchoolClass, Section
from accounts.models import AuditLog, UserProfile
from finance.exceptions import BankAccountRequired, FinanceError, InvalidPaymentAmount
from finance.models import CashTransaction
from students.models import AdmissionFeePlan, Guardian, Student, StudentEnrollment

from .models import FeeHead, FeeStructure, Receipt, StudentConcession, StudentFee
from .services import (
    apply_concessions, cancel_invoice, cancel_receipt, create_receipt, generate_admission_invoices,
    generate_monthly_invoices, invoice_status, student_dues,
)


class FeeWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal')
        cls.year = AcademicYear.objects.create(year_name='2026–27', start_date=date(2026, 7, 1),
                                               end_date=date(2027, 6, 30), is_current=True)
        cls.school_class = SchoolClass.objects.create(class_name='Grade One')
        cls.section = Section.objects.create(school_class=cls.school_class, section_name='A')
        guardian = Guardian.objects.create(full_name='Salman Khan', cnic='12345-1234567-1', phone='03001234567',
                                            relation='Father', address='Main Street')
        cls.student = Student.objects.create(
            first_name='Sara', last_name='Khan', gender='Female', date_of_birth=date(2020, 1, 1),
            admission_date=date(2026, 7, 3), admission_class=cls.school_class, guardian=guardian, father_name='Salman Khan',
        )
        cls.enrollment = StudentEnrollment.objects.create(student=cls.student, academic_year=cls.year,
                                                          school_class=cls.school_class, section=cls.section, roll_no=1)
        cls.head = FeeHead.objects.create(name='Tuition Fee', is_recurring=True)
        cls.month = date(2026, 10, 1)
        cls.due_date = date(2026, 10, 10)

    def setUp(self):
        self.client.force_login(self.admin)

    def invoice(self):
        return StudentFee.objects.create(
            enrollment=self.enrollment, fee_head=self.head, month_year=self.month, gross_amount=Decimal('2000.00'),
            net_amount=Decimal('2000.00'), due_date=self.due_date, source=StudentFee.Source.REGULAR,
        )

    def test_receipt_payment_cancellation_dues_print_and_ledger(self):
        fee = self.invoice()
        account_url = reverse('fees:student', args=[self.student.pk])
        data = {'invoice_ids': [fee.pk], f'amount_{fee.pk}': '1500.00', 'payment_mode': 'Cash'}
        result = self.client.post(account_url, data)
        receipt = Receipt.objects.get()
        self.assertRedirects(result, reverse('fees:receipt', args=[receipt.pk]))
        self.assertEqual(receipt.receipt_no, f'R-{timezone.localdate().year}-00001')
        self.assertEqual(student_dues(self.student.pk), Decimal('500.00'))
        self.assertEqual(receipt.remaining_balance, Decimal('500.00'))
        self.assertEqual(invoice_status(fee, date(2026, 10, 11)), 'Partial')
        self.assertContains(self.client.get(reverse('fees:monthly'), {'status': 'Partial', 'section': self.section.pk}),
                            self.student.full_name)
        self.assertNotContains(self.client.get(reverse('fees:monthly'), {'status': 'Overdue'}), self.student.full_name)
        printable = self.client.get(reverse('fees:print', args=[receipt.pk]))
        for value in ('Al-Habib School', receipt.receipt_no, 'Tuition Fee', 'Remaining balance', '500.00'):
            self.assertContains(printable, value)
        cancel = reverse('fees:cancel_receipt', args=[receipt.pk])
        self.assertContains(self.client.post(cancel, {'reason': ' '}), 'This field is required')
        self.assertEqual(student_dues(self.student.pk), Decimal('500.00'))
        self.assertRedirects(self.client.post(cancel, {'reason': 'Incorrect allocation'}),
                             reverse('fees:receipt', args=[receipt.pk]))
        self.assertEqual(student_dues(self.student.pk), Decimal('2000.00'))
        self.assertEqual(invoice_status(fee, date(2026, 10, 11)), 'Overdue')
        self.assertEqual(list(CashTransaction.objects.order_by('pk').values_list('direction', 'amount', 'is_reversal')),
                         [('In', Decimal('1500.00'), False), ('Out', Decimal('1500.00'), True)])
        with self.assertRaises(FinanceError):
            cancel_receipt(receipt, 'Repeat', self.admin)
        self.assertEqual(AuditLog.objects.filter(table_name='fees_receipt', record_id=str(receipt.pk)).count(), 2)
        self.assertContains(self.client.get(reverse('fees:print', args=[receipt.pk])), 'Cancelled')
        with self.assertRaises(ProtectedError):
            receipt.delete()

    def test_overpayment_account_requirement_and_preserved_invoice(self):
        fee = self.invoice()
        for amount in ('0', '-1', '2000.01'):
            with self.assertRaises(InvalidPaymentAmount):
                create_receipt(self.student, [(fee, amount)], 'Cash', None, self.admin)
        with self.assertRaises(BankAccountRequired):
            create_receipt(self.student, [(fee, '1000.00')], 'Online', None, self.admin)
        self.assertFalse(Receipt.objects.exists())
        self.assertFalse(CashTransaction.objects.exists())
        first = create_receipt(self.student, [(fee, '1000.005')], 'Cash', None, self.admin)
        self.assertTrue(first.receipt_no.endswith('-00001'))
        self.assertEqual(first.total_amount, Decimal('1000.01'))
        with self.assertRaises(FinanceError):
            cancel_invoice(fee, 'Wrong charge', self.admin)
        cancel_receipt(first, 'Wrong charge', self.admin)
        cancel_invoice(fee, 'Wrong charge', self.admin)
        self.assertEqual(student_dues(self.student.pk), Decimal('0.00'))
        self.assertTrue(StudentFee.objects.get(pk=fee.pk).is_cancelled)
        with self.assertRaises(ProtectedError):
            StudentFee.objects.filter(pk=fee.pk).delete()

    def test_monthly_generation_concessions_and_admission_invoices(self):
        FeeStructure.objects.create(academic_year=self.year, school_class=self.school_class, fee_head=self.head,
                                    amount=Decimal('2000.00'), due_day=31)
        AdmissionFeePlan.objects.create(
            student=self.student, admission_fee=Decimal('500.00'), tuition_fee=Decimal('1800.00'),
            card_fee=Decimal('100.00'), exam_fee=Decimal('0.00'), concession_amount=Decimal('250.00'),
        )
        approved = self.client.post(reverse('fees:add_setup', args=['concessions']), {
            'enrollment': self.enrollment.pk, 'discount_type': 'Percent', 'discount_value': '10.25',
            'reason': 'Approved assistance', 'from_month': '2026-10', 'to_month': '2026-11',
        })
        self.assertRedirects(approved, reverse('fees:setup'))
        self.assertEqual(StudentConcession.objects.get().approved_by, self.admin)
        self.assertEqual(apply_concessions(self.enrollment, self.head, self.month, Decimal('10.00')), Decimal('1.03'))
        self.assertEqual(generate_admission_invoices(self.student, self.admin), 3)
        self.assertEqual(generate_admission_invoices(self.student, self.admin), 0)
        self.assertEqual(student_dues(self.student.pk), Decimal('2150.00'))
        self.assertEqual(generate_monthly_invoices(date(2026, 7, 1), self.admin), 0)
        self.assertEqual(generate_monthly_invoices(self.month, self.admin), 1)
        streamed = StringIO()
        call_command('generate_invoices', month='2026-10', stdout=streamed)
        self.assertIn('Created 0 invoice(s)', streamed.getvalue())
        monthly = StudentFee.objects.get(source=StudentFee.Source.REGULAR)
        self.assertEqual(monthly.net_amount, Decimal('1795.00'))
        self.assertEqual(monthly.due_date, date(2026, 10, 31))
        self.assertEqual(AuditLog.objects.filter(table_name='fees_studentfee', action='Create').count(), 4)
        self.assertContains(self.client.get(reverse('fees:collect'), {'q': '12345-1234567-1'}), self.student.full_name)
        self.assertContains(self.client.get(reverse('fees:collect'), {'q': self.student.registration_no}), self.student.full_name)

    def test_teacher_forbidden_on_every_new_route(self):
        teacher = User.objects.create_user('teacher')
        UserProfile.objects.create(user=teacher, role='Teacher', must_change_password=True)
        self.client.force_login(teacher)
        routes = {
            'fees:collect': [], 'fees:monthly': [], 'fees:student': [1], 'fees:admission': [1],
            'fees:add_invoice': [1], 'fees:cancel_invoice': [1], 'fees:receipts': [], 'fees:receipt': [1],
            'fees:print': [1], 'fees:cancel_receipt': [1], 'fees:setup': [], 'fees:add_setup': ['heads'],
            'fees:edit_setup': ['structures', 1], 'finance:ledger': [], 'finance:expenses': [],
            'finance:add_expense': [], 'finance:payroll': [], 'finance:pay_salary': [],
            'finance:cancel_payment': ['expenses', 1], 'finance:options': ['banks'],
            'finance:add_option': ['banks'], 'finance:edit_option': ['categories', 1],
        }
        for name, args in routes.items():
            with self.subTest(route=name):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 403)
                self.assertEqual(self.client.post(reverse(name, args=args)).status_code, 403)
