from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import AcademicYear, SchoolClass, Section, Subject
from accounts.models import AuditLog, SystemSettings, UserProfile
from exams.models import Exam, ExamResult, ExamSubject, Mark
from fees.models import FeeHead, StudentFee
from fees.services import create_receipt, invoice_balance, student_dues
from staff.models import Staff, TeacherAssignment
from students.models import Guardian, Student, StudentEnrollment, StudentExit

from .exceptions import DocumentError, DocumentFeePending, DuesPending
from .models import DisciplineCase, DocumentLog, Promotion
from .services import (
    approve_promotion, issue_document, propose_discipline_case, record_student_exit, suggest_promotion,
    verify_discipline_case,
)


class DocumentsWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal')
        cls.teacher = User.objects.create_user('teacher')
        cls.staff = Staff.objects.create(full_name='Amina Teacher', staff_type='Teacher', cnic='12345-2234567-1',
                                         phone='03001234567', join_date=date(2026, 7, 1))
        cls.profile = UserProfile.objects.create(user=cls.teacher, staff=cls.staff, role='Teacher')
        cls.year = AcademicYear.objects.create(year_name='2026–27', start_date=date(2026, 7, 1),
                                               end_date=date(2027, 6, 30), is_current=True)
        cls.next_year = AcademicYear.objects.create(year_name='2027–28', start_date=date(2027, 7, 1),
                                                    end_date=date(2028, 6, 30))
        cls.school_class = SchoolClass.objects.create(class_name='Grade One', display_order=1)
        cls.target_class = SchoolClass.objects.create(class_name='Grade Two', display_order=2)
        cls.section = Section.objects.create(school_class=cls.school_class, section_name='A')
        cls.other_section = Section.objects.create(school_class=cls.school_class, section_name='B')
        cls.target_section = Section.objects.create(school_class=cls.target_class, section_name='A')
        cls.subject = Subject.objects.create(subject_name='Maths', subject_code='MTH')
        TeacherAssignment.objects.create(staff=cls.staff, school_class=cls.school_class, section=cls.section,
                                         subject=cls.subject, academic_year=cls.year)
        guardian = Guardian.objects.create(full_name='Salman Khan', cnic='12345-1234567-1', phone='03001234567',
                                            relation='Father', address='Main Street')
        cls.student = Student.objects.create(
            first_name='Sara', last_name='Khan', father_name='Salman Khan', gender='Female', date_of_birth=date(2020, 1, 1),
            admission_date=date(2026, 7, 3), admission_class=cls.school_class, guardian=guardian,
        )
        cls.other = Student.objects.create(
            first_name='Noor', last_name='Khan', father_name='Salman Khan', gender='Female', date_of_birth=date(2019, 8, 1),
            admission_date=date(2026, 7, 3), admission_class=cls.school_class, guardian=guardian,
        )
        cls.enrollment = StudentEnrollment.objects.create(student=cls.student, academic_year=cls.year,
            school_class=cls.school_class, section=cls.section, roll_no=2)
        cls.other_enrollment = StudentEnrollment.objects.create(student=cls.other, academic_year=cls.year,
            school_class=cls.school_class, section=cls.other_section, roll_no=1)
        cls.exam = Exam.objects.create(name='Final Term', exam_type=Exam.Type.FINAL_TERM, academic_year=cls.year,
                                      start_date=date(2026, 11, 10), end_date=date(2026, 11, 15), is_locked=True)
        ExamSubject.objects.create(exam=cls.exam, school_class=cls.school_class, subject=cls.subject,
                                   total_marks=100, pass_marks=40, exam_date=date(2026, 11, 12))
        Mark.objects.create(exam=cls.exam, enrollment=cls.enrollment, subject=cls.subject,
                            obtained_marks=Decimal('75'), entered_by=cls.admin)
        ExamResult.objects.create(exam=cls.exam, enrollment=cls.enrollment, total_obtained=Decimal('75'),
                                  total_max=Decimal('100'), percentage=Decimal('75'), grade='B',
                                  class_rank=1, section_rank=1, result_status='Pass')

    def setUp(self):
        self.client.force_login(self.admin)
        private_root = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(PRIVATE_MEDIA_ROOT=private_root))

    def dues_invoice(self, amount='300.00', *, head_name='Tuition Fee', source=StudentFee.Source.REGULAR):
        head, _ = FeeHead.objects.get_or_create(name=head_name)
        return StudentFee.objects.create(
            enrollment=self.enrollment, fee_head=head, month_year=date(2026, 11, 1), due_date=date(2026, 11, 10),
            gross_amount=Decimal(amount), net_amount=Decimal(amount), source=source,
        )

    @staticmethod
    def permission():
        return SimpleUploadedFile('signed.pdf', b'%PDF-1.4\n%%EOF', content_type='application/pdf')

    def test_dues_block_and_written_override_preserve_balance_and_private_file(self):
        self.dues_invoice()
        url = reverse('documents:issue', args=[self.student.pk])
        blocked = self.client.post(url, {'document_type': 'StudentCard'})
        self.assertContains(blocked, 'PKR 300.00 in dues')
        self.assertContains(blocked, 'Principal Written Permission Override')
        self.assertFalse(DocumentLog.objects.exists())
        with self.assertRaises(DuesPending) as denied:
            issue_document(self.student, 'MarkSheetDMC', self.admin, self.permission(), ' ')
        self.assertEqual(denied.exception.dues, Decimal('300.00'))
        with self.assertRaises(DocumentError):
            issue_document(self.student, 'StudentCard', self.admin, SimpleUploadedFile('fake.pdf', b'not a PDF'), 'Approved')
        with self.assertRaises(DocumentFeePending) as pending:
            issue_document(self.student, 'StudentCard', self.admin, self.permission(), 'Approved')
        fee = pending.exception.invoice
        self.assertEqual((fee.source, fee.net_amount), (StudentFee.Source.DOCUMENT, Decimal('100.00')))
        self.assertEqual(student_dues(self.student.pk), Decimal('400.00'))
        self.assertFalse(DocumentLog.objects.exists())
        self.assertEqual(list(Path(self.settings_path()).iterdir()), [])
        create_receipt(self.student, [(fee, Decimal('100.00'))], 'Cash', None, self.admin)
        result = self.client.post(url, {
            'document_type': 'StudentCard', 'override_file': self.permission(), 'override_reason': 'Principal approved',
        })
        log = DocumentLog.objects.get()
        self.assertRedirects(result, reverse('documents:print', args=[log.pk]))
        self.assertEqual(log.dues_at_issue, Decimal('300.00'))
        self.assertEqual(log.fee_invoice, fee)
        self.assertEqual(log.overridden_by, self.admin)
        self.assertTrue(AuditLog.objects.filter(table_name='documents_documentlog', action='Override').exists())
        self.assertTrue(Path(log.override_file.path).is_relative_to(self.settings_path()))
        with self.assertRaises(ValueError):
            _ = log.override_file.url
        protected = reverse('documents:permission', args=[log.pk])
        response = self.client.get(protected)
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn('no-store', response['Cache-Control'])
        self.assertTrue(b''.join(response.streaming_content).startswith(b'%PDF-'))
        self.assertContains(self.client.get(reverse('documents:log'), {'overridden': 'yes'}), protected)
        print_url = reverse('documents:print', args=[log.pk])
        printed = self.client.get(print_url)
        self.assertContains(printed, 'Principal Signature')
        self.assertNotContains(printed, 'Principal approved')
        self.assertEqual(self.client.get(f'/media/{log.override_file.name}').status_code, 404)
        self.profile.must_change_password = True
        self.profile.save(update_fields=['must_change_password'])
        self.client.force_login(self.teacher)
        for path in (
            url, protected, print_url, reverse('documents:log'), reverse('documents:discipline'),
            reverse('documents:case', args=[1]), reverse('documents:promotions'), reverse('documents:approve', args=[self.enrollment.pk]),
            reverse('documents:exits'), reverse('students:record_exit', args=[self.student.pk]),
        ):
            self.assertEqual(self.client.get(path).status_code, 403)
        with self.assertRaises(PermissionDenied):
            issue_document(self.student, 'StudentCard', self.teacher, self.permission(), 'Approved')

    def settings_path(self):
        from django.conf import settings
        return Path(settings.PRIVATE_MEDIA_ROOT)

    def test_certificate_charge_idempotence_and_admission_card_reuse(self):
        card = self.dues_invoice('100.00', head_name='Student Card', source=StudentFee.Source.ADMISSION)
        create_receipt(self.student, [(card, '100.00')], 'Cash', None, self.admin)
        self.assertEqual(issue_document(self.student, 'StudentCard', self.admin).fee_invoice, card)
        references = []
        for _ in range(2):
            with self.assertRaises(DocumentFeePending) as pending:
                issue_document(self.student, 'Bonafide', self.admin)
            references.append(pending.exception.invoice.pk)
        self.assertEqual(references[0], references[1])
        invoice = StudentFee.objects.get(pk=references[0])
        self.assertEqual(invoice.net_amount, Decimal('200.00'))
        create_receipt(self.student, [(invoice, '200.00')], 'Cash', None, self.admin)
        self.assertEqual(issue_document(self.student, 'Bonafide', self.admin).fee_invoice, invoice)
        with self.assertRaises(DocumentFeePending) as new_charge:
            issue_document(self.student, 'Character', self.admin)
        self.assertNotEqual(new_charge.exception.invoice.pk, invoice.pk)

    def test_printed_exam_records_and_exit_link(self):
        issue_url = reverse('documents:issue', args=[self.student.pk])
        self.assertContains(self.client.get(issue_url), 'Final Term')
        dmc = issue_document(self.student, 'MarkSheetDMC', self.admin, exam=self.exam)
        result = self.client.get(reverse('documents:print', args=[dmc.pk]))
        self.assertContains(result, '75.00%')
        self.assertContains(result, 'Maths')
        slip = issue_document(self.student, 'RollSlip', self.admin, exam=self.exam)
        self.assertContains(self.client.get(reverse('documents:print', args=[slip.pk])), '2026-11-12')
        SystemSettings.objects.filter(pk='CertificateFee').update(setting_value='0')
        exit_entry = record_student_exit(self.student, timezone.localdate(), 'Migrated', 'Family moved',
                                         'New School', self.admin)
        transfer = issue_document(self.student, 'Transfer', self.admin, exit_entry=exit_entry)
        exit_entry.refresh_from_db()
        self.assertEqual(exit_entry.transfer_cert_log, transfer)
        self.assertEqual(issue_document(self.student, 'Transfer', self.admin, exit_entry=exit_entry), transfer)
        history = self.client.get(reverse('documents:exits'), {'exit_type': 'Migrated'})
        self.assertContains(history, reverse('documents:print', args=[transfer.pk]))
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, Student.Status.MIGRATED)
        self.assertEqual(StudentEnrollment.objects.filter(student=self.student).count(), 1)

    def test_teacher_proposal_and_admin_verification_post_fine_once(self):
        self.client.force_login(self.teacher)
        url = reverse('documents:propose')
        data = {'case_date': timezone.localdate().isoformat(), 'description': 'Classroom incident', 'fine_amount': '250.50'}
        self.assertEqual(self.client.post(url, {**data, 'enrollment': self.other_enrollment.pk}).status_code, 403)
        self.assertRedirects(self.client.post(url, {**data, 'enrollment': self.enrollment.pk}), url)
        case = DisciplineCase.objects.get()
        self.assertEqual(case.status, DisciplineCase.Status.PROPOSED)
        self.assertIsNone(case.fine_invoice)
        self.assertEqual(student_dues(self.student.pk), Decimal('0.00'))
        with self.assertRaises(PermissionDenied):
            verify_discipline_case(case, self.teacher)
        self.client.force_login(self.admin)
        review = reverse('documents:case', args=[case.pk])
        self.assertRedirects(self.client.post(review, {'action': 'verify', 'fine_amount': '300.75', 'action_taken': 'Reviewed'}), review)
        case.refresh_from_db()
        self.assertEqual(case.status, DisciplineCase.Status.VERIFIED)
        self.assertEqual(case.verified_by, self.admin)
        self.assertEqual(case.fine_invoice.source, StudentFee.Source.FINE)
        self.assertEqual(case.fine_invoice.source_ref_id, case.pk)
        self.assertEqual(invoice_balance(case.fine_invoice), Decimal('300.75'))
        self.assertEqual(student_dues(self.student.pk), Decimal('300.75'))
        self.assertEqual(verify_discipline_case(case, self.admin).fine_invoice_id, case.fine_invoice_id)
        self.assertContains(self.client.get(reverse('documents:discipline')), reverse('fees:invoice', args=[case.fine_invoice_id]))
        self.assertTrue(AuditLog.objects.filter(table_name='documents_disciplinecase', action='Update').exists())

    def test_promotion_creates_next_year_placement_and_audits(self):
        StudentEnrollment.objects.create(student=self.other, academic_year=self.next_year, school_class=self.target_class,
                                         section=self.target_section, roll_no=1)
        self.assertEqual(suggest_promotion(self.enrollment), Promotion.Decision.PROMOTED)
        self.assertEqual(suggest_promotion(self.other_enrollment), Promotion.Decision.DETAINED)
        SystemSettings.objects.update_or_create(setting_key='PromotionMinPercentage', defaults={'setting_value': '80'})
        self.assertEqual(suggest_promotion(self.enrollment), Promotion.Decision.DETAINED)
        SystemSettings.objects.filter(pk='PromotionMinPercentage').update(setting_value='40')
        query = {'year': self.year.pk, 'school_class': self.school_class.pk, 'exam': self.exam.pk}
        page = self.client.get(reverse('documents:promotions'), query)
        self.assertContains(page, '75.00%')
        self.assertContains(page, 'Approve suggested decision')
        url = reverse('documents:approve', args=[self.enrollment.pk])
        posted = self.client.post(url, {'decision': 'Promoted', 'to_class': self.target_class.pk,
                                        'to_section': self.target_section.pk, 'exam': self.exam.pk})
        self.assertEqual(posted.status_code, 302)
        record = Promotion.objects.get()
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.result, StudentEnrollment.Result.PROMOTED)
        self.assertEqual(record.from_enrollment, self.enrollment)
        self.assertEqual(record.based_on_exam, self.exam)
        self.assertEqual(record.to_enrollment.academic_year, self.next_year)
        self.assertEqual(record.to_enrollment.roll_no, 2)
        self.assertEqual(approve_promotion(self.enrollment, 'Promoted', self.target_class, self.target_section,
                                           self.exam, self.admin), record)
        self.assertTrue(AuditLog.objects.filter(table_name='documents_promotion', action='Create').exists())
