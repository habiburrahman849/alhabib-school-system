from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import include, path, reverse
from openpyxl import load_workbook

from accounts.models import AuditLog, SavedReportTemplate
from academics.models import AcademicYear, SchoolClass, Section
from attendance.models import StaffAttendance
from config.urls import urlpatterns as project_urlpatterns
from fees.models import FeeHead, Receipt, ReceiptItem, StudentFee
from finance.models import Expense, ExpenseCategory
from reports.engine import dataframe
from reports.registry import register, registry
from staff.models import Staff
from students.models import Student, StudentEnrollment

urlpatterns = [path('reports/', include('reports.urls')), *project_urlpatterns]


@override_settings(ROOT_URLCONF='reports.tests')
class ReportTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'password')
        self.teacher = User.objects.create_user('teacher', password='password')

    def test_registry_and_access(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('reports:index')).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(len(registry), 7)
        self.assertEqual({report.title for report in registry.values()}, {
            'Fee Collection by Month', 'Target vs Actual', 'Fee Defaulters',
            'Daily Expense Pivot Report', 'Staff Attendance & Hours Ranking',
            'Class Strength & Left/Migrated Students Report', 'Exam Results & Pass % Summary',
        })
        for key in registry:
            self.assertEqual(self.client.get(reverse('reports:report', args=[key])).status_code, 200)
        self.assertEqual(self.client.get(reverse('reports:report', args=['unknown'])).status_code, 404)

    def test_duplicate_registration_rejected(self):
        with self.assertRaises(ValueError):
            register('class_strength', 'Duplicate', {}, columns=())(lambda filters: None)

    def test_filters_and_audited_private_templates(self):
        self.client.force_login(self.admin)
        save = reverse('reports:save_template', args=['daily_expense_pivot'])
        self.assertEqual(self.client.post(save, {'start': '2026-02-01', 'end': '2026-01-01'}).status_code, 400)
        self.assertEqual(self.client.post(save, {'start': '2026-01-01'}).status_code, 302)
        saved = SavedReportTemplate.objects.get()
        self.assertEqual(saved.filter_json, {'start': '2026-01-01'})
        self.assertTrue(AuditLog.objects.filter(action='Create', record_id=str(saved.pk)).exists())
        other = User.objects.create_superuser('other', 'other@example.com', 'password')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('reports:use_template', args=[saved.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('reports:delete_template', args=[saved.pk])).status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse('reports:delete_template', args=[saved.pk])).status_code, 302)
        self.assertTrue(AuditLog.objects.filter(action='Delete', record_id=str(saved.pk)).exists())

    def test_audit_failure_rolls_back_save(self):
        self.client.force_login(self.admin)
        with patch('reports.services.record_event', side_effect=RuntimeError('audit failed')):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse('reports:save_template', args=['daily_expense_pivot']))
        self.assertFalse(SavedReportTemplate.objects.exists())

    def test_pagination_export_and_decimal_dataframe(self):
        category = ExpenseCategory.objects.create(name='=Supplies')
        Expense.objects.bulk_create([
            Expense(expense_date=date(2026, 1, 1) + timedelta(days=i), category=category, amount=Decimal('12.34'),
                    description='=1+1', paid_by=self.admin, payment_mode='Cash') for i in range(51)
        ])
        self.client.force_login(self.admin)
        url = reverse('reports:report', args=['daily_expense_pivot'])
        response = self.client.get(url)
        self.assertEqual(response.context['page'].paginator.count, 51)
        self.assertEqual(len(response.context['page'].object_list), 25)
        self.assertEqual(len(self.client.get(url, {'page': 3}).context['page'].object_list), 1)
        self.assertEqual(dataframe('daily_expense_pivot', {})['=Supplies'].iloc[0], Decimal('12.34'))
        self.assertContains(response, '=Supplies')
        response = self.client.get(url, {'output': 'excel'})
        sheet = load_workbook(BytesIO(response.content), read_only=True).active
        rows = list(sheet.values)
        self.assertEqual(len(rows), 52)
        self.assertEqual(rows[0], ('expense_date', "'=Supplies"))
        printed = self.client.get(url, {'output': 'print'})
        self.assertContains(printed, '=Supplies')
        self.assertContains(printed, '12.34', count=51)

    def test_expense_pivot_aggregates_and_filters(self):
        a = ExpenseCategory.objects.create(name='A')
        b = ExpenseCategory.objects.create(name='B')
        for day, category, amount in [(1, a, '0.10'), (1, a, '0.20'), (1, b, '2.00'), (2, b, '3.00')]:
            Expense.objects.create(expense_date=date(2026, 1, day), category=category, amount=Decimal(amount), paid_by=self.admin, payment_mode='Cash')
        result = dataframe('daily_expense_pivot', {})
        self.assertEqual(list(result.columns), ['expense_date', 'A', 'B'])
        self.assertEqual(result.iloc[0]['A'], Decimal('0.30'))
        self.assertEqual(result.iloc[0]['B'], Decimal('2.00'))
        self.assertEqual(result.iloc[1]['A'], Decimal('0.00'))
        self.assertEqual(list(dataframe('daily_expense_pivot', {'start': date(2026, 1, 2)}).columns), ['expense_date', 'B'])
        self.assertTrue(dataframe('daily_expense_pivot', {'start': date(2027, 1, 1)}).empty)

    def test_staff_ranking(self):
        first = Staff.objects.create(full_name=' =First')
        second = Staff.objects.create(full_name='Second')
        for staff, hours in [(first, '8.00'), (second, '4.00')]:
            StaffAttendance.objects.create(staff=staff, attendance_date=date(2026, 1, 1), status='Present', source='Manual', hours_worked=Decimal(hours))
        result = dataframe('staff_attendance_ranking', {})
        self.assertEqual(list(result['rank']), [1, 2])
        self.assertEqual(list(result['staff__full_name']), [' =First', 'Second'])
        self.client.force_login(self.admin)
        url = reverse('reports:report', args=['staff_attendance_ranking'])
        sheet = load_workbook(BytesIO(self.client.get(url, {'output': 'excel'}).content), read_only=True).active
        rows = list(sheet.values)
        self.assertEqual(rows[0][0], 'rank')
        self.assertEqual(rows[1][2], "' =First")
        self.assertContains(self.client.get(url, {'output': 'print'}), 'rank')

    def test_expense_category_named_like_date_column(self):
        category = ExpenseCategory.objects.create(name='expense_date')
        Expense.objects.create(expense_date=date(2026, 1, 1), category=category, amount=Decimal('1.00'), paid_by=self.admin, payment_mode='Cash')
        frame = dataframe('daily_expense_pivot', {})
        self.assertEqual(list(frame.columns), ['expense_date', 'expense_date'])
        self.assertEqual(frame.iloc[0, 1], Decimal('1.00'))

    def test_fee_aggregates_exclude_cancelled_receipts_and_filter(self):
        year = AcademicYear.objects.create(year_name='2025', start_date=date(2025, 1, 1), end_date=date(2025, 12, 31))
        school_class = SchoolClass.objects.create(class_name='One')
        section = Section.objects.create(school_class=school_class, section_name='A')
        student = Student.objects.create(registration_no='S1', first_name='A', status='Draft')
        enrollment = StudentEnrollment.objects.create(student=student, academic_year=year, school_class=school_class, section=section, roll_no=1)
        head = FeeHead.objects.create(name='Tuition')
        fee = StudentFee.objects.create(enrollment=enrollment, fee_head=head, month_year=date(2025, 1, 1), due_date=date(2025, 1, 10), gross_amount=Decimal('100.00'), net_amount=Decimal('100.00'), source='Regular')
        receipt = Receipt.objects.create(receipt_no='R1', student=student, receipt_date=date(2025, 2, 1), total_amount=Decimal('25.50'), payment_mode='Cash', received_by=self.admin)
        ReceiptItem.objects.create(receipt=receipt, student_fee=fee, amount_paid=Decimal('25.50'))
        target = dataframe('target_vs_actual', {'year': year}).iloc[0]
        self.assertEqual(target['target'], Decimal('100.00'))
        self.assertEqual(target['actual'], Decimal('25.50'))
        self.assertEqual(target['outstanding'], Decimal('74.50'))
        self.assertEqual(dataframe('fee_defaulters', {})['outstanding'].iloc[0], Decimal('74.50'))
        self.assertEqual(dataframe('fee_collection_by_month', {'payment_mode': 'Cash'})['total_collected'].iloc[0], Decimal('25.50'))
        self.assertTrue(dataframe('fee_collection_by_month', {'payment_mode': 'Bank'}).empty)
        Receipt.objects.filter(pk=receipt.pk).update(is_cancelled=True)
        self.assertTrue(dataframe('fee_collection_by_month', {}).empty)
        self.assertEqual(dataframe('target_vs_actual', {})['actual'].iloc[0], Decimal('0.00'))
