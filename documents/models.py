from django.conf import settings
from django.db import models
from django.db.models import Q

from finance.money import ZERO, money_field

from .storage import PermissionStorage


class DocumentLog(models.Model):
    class Type(models.TextChoices):
        STUDENT_CARD = 'StudentCard', 'Student Card'
        BONAFIDE = 'Bonafide', 'Bonafide Certificate'
        CHARACTER = 'Character', 'Character Certificate'
        TRANSFER = 'Transfer', 'Transfer Certificate'
        DMC = 'MarkSheetDMC', 'Mark Sheet / DMC'
        ROLL_SLIP = 'RollSlip', 'Roll Number Slip'

    student = models.ForeignKey('students.Student', on_delete=models.PROTECT, related_name='issued_documents')
    document_type = models.CharField(max_length=14, choices=Type)
    issue_date = models.DateField(db_index=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='school_documents_issued')
    fee_invoice = models.ForeignKey('fees.StudentFee', null=True, blank=True, on_delete=models.PROTECT)
    dues_at_issue = money_field(default=ZERO)
    overridden_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='school_documents_overridden')
    override_reason = models.TextField(blank=True)
    override_file = models.FileField(upload_to='permissions/', blank=True, null=True, storage=PermissionStorage())
    remarks = models.TextField(blank=True)
    enrollment = models.ForeignKey('students.StudentEnrollment', on_delete=models.PROTECT, null=True, blank=True)
    exam = models.ForeignKey('exams.Exam', on_delete=models.PROTECT, null=True, blank=True)
    print_data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ('-issue_date', '-pk')
        constraints = [
            models.CheckConstraint(condition=Q(dues_at_issue__gte=0), name='documents_issue_dues_nonnegative'),
        ]

    def __str__(self):
        return f'{self.get_document_type_display()} · {self.student} · {self.issue_date}'


class DisciplineCase(models.Model):
    class Status(models.TextChoices):
        PROPOSED = 'Proposed'
        VERIFIED = 'Verified'
        REJECTED = 'Rejected'
        RESOLVED = 'Resolved'

    enrollment = models.ForeignKey('students.StudentEnrollment', on_delete=models.PROTECT)
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='discipline_cases_reported')
    case_date = models.DateField(db_index=True)
    description = models.TextField()
    action_taken = models.TextField(blank=True)
    fine_amount = money_field(default=ZERO)
    status = models.CharField(max_length=8, choices=Status, default=Status.PROPOSED)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='discipline_cases_verified')
    verified_at = models.DateTimeField(null=True, blank=True)
    fine_invoice = models.ForeignKey('fees.StudentFee', null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ('-case_date', '-pk')
        constraints = [
            models.CheckConstraint(condition=Q(fine_amount__gte=0), name='documents_discipline_fine_nonnegative'),
        ]


class Promotion(models.Model):
    class Decision(models.TextChoices):
        PROMOTED = 'Promoted'
        DETAINED = 'Detained'

    student = models.ForeignKey('students.Student', on_delete=models.PROTECT)
    from_enrollment = models.ForeignKey('students.StudentEnrollment', on_delete=models.PROTECT, related_name='promotions_from')
    to_enrollment = models.ForeignKey('students.StudentEnrollment', null=True, blank=True,
                                      on_delete=models.PROTECT, related_name='promotions_to')
    decision = models.CharField(max_length=8, choices=Decision)
    based_on_exam = models.ForeignKey('exams.Exam', null=True, blank=True, on_delete=models.PROTECT)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    approved_at = models.DateTimeField()
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ('-approved_at', '-pk')
        constraints = [
            models.UniqueConstraint(fields=['from_enrollment'], name='documents_one_promotion_per_enrollment'),
        ]
