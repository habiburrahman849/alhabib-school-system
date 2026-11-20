import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.db.models import F, Q
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from accounts.models import SystemSettings

from .locking import lock_student_records


def normalize_identity(value):
    return re.sub(r'[\s-]+', '', value).upper()


ADMISSION_DOCUMENT_FIELDS = ('form_b_file', 'parent_cnic_file', 'parent_cnic_front', 'parent_cnic_back',
                             'domicile_file', 'other_document_file', 'school_leaving_certificate_file')
GUARDIAN_ROLES = ('Father', 'Mother', 'Brother', 'Uncle', 'Other')
STUDENT_RELATIONS = ('Son', 'Daughter', 'Nephew', 'Other')
OCCUPATIONS = ('Teacher', 'Engineer', 'Government Employee', 'Civil Servant', 'Labor', 'Business',
               'Farmer', 'Retired / Pensioner', 'Currently Student', 'Other')


def choices(values):
    return [(value, value) for value in values]


def available_registration(year, using='default'):
    prefix = SystemSettings.objects.using(using).filter(pk='RegNoPrefix').values_list('setting_value', flat=True).first()
    prefix = (prefix or 'ALH').strip().upper()
    if not re.fullmatch(r'[A-Z][A-Z0-9]{0,11}', prefix):
        prefix = 'ALH'
    codes = Student.objects.using(using).filter(registration_no__endswith=f'-{year}').values_list('registration_no', flat=True)
    pattern = re.compile(rf'[A-Za-z][A-Za-z0-9]*-([0-9]{{3,}})-{year}')
    highest = max((int(match[1]) for code in codes if (match := pattern.fullmatch(code))), default=0)
    return f'{prefix}-{highest + 1:03d}-{year}'


class Guardian(models.Model):
    full_name = models.CharField(max_length=150)
    cnic = models.CharField('CNIC', max_length=20, db_index=True)
    occupation = models.CharField(max_length=100, blank=True, choices=choices(OCCUPATIONS))
    occupation_other = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=30)
    phone2 = models.CharField('alternate phone', max_length=30, blank=True)
    whatsapp = models.CharField('WhatsApp', max_length=30, blank=True)
    address = models.TextField()
    relation = models.CharField(max_length=50, choices=choices(GUARDIAN_ROLES))
    relation_other = models.CharField(max_length=50, blank=True)
    student_relation = models.CharField(max_length=50, choices=choices(STUDENT_RELATIONS), blank=True)
    student_relation_other = models.CharField(max_length=50, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['full_name', 'pk']

    def save(self, **kwargs):
        self.cnic = normalize_identity(self.cnic)
        super().save(**kwargs)

    def __str__(self):
        return self.full_name

    @property
    def relation_label(self):
        return self.relation_other if self.relation == 'Other' and self.relation_other else self.relation

    @property
    def occupation_label(self):
        return self.occupation_other if self.occupation == 'Other' and self.occupation_other else self.occupation

    @property
    def student_relation_label(self):
        return self.student_relation_other if self.student_relation == 'Other' else self.student_relation


class StudentQuerySet(models.QuerySet):
    def delete(self):
        raise ProtectedError('Use student status to archive student records.', self)


class Student(models.Model):
    class Gender(models.TextChoices):
        MALE = 'Male'
        FEMALE = 'Female'

    class Status(models.TextChoices):
        DRAFT = 'Draft'
        ACTIVE = 'Active'
        LEFT = 'Left'
        MIGRATED = 'Migrated'
        ALUMNI = 'Alumni'

    registration_no = models.CharField('registration no.', max_length=32, unique=True, blank=True)
    gr_no = models.CharField('GR no.', max_length=40, blank=True, db_index=True)
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80, blank=True)
    gender = models.CharField(max_length=10, choices=Gender)
    date_of_birth = models.DateField(null=True)
    form_b = models.CharField('Form B', max_length=32, blank=True, db_index=True)
    photo = models.ImageField(upload_to='students/photos/', blank=True, null=True)
    admission_date = models.DateField(null=True)
    admission_class = models.ForeignKey('academics.SchoolClass', on_delete=models.PROTECT, related_name='admissions', null=True)
    father_name = models.CharField(max_length=150)
    home_address = models.TextField()
    permanent_address = models.TextField(blank=True)
    tehsil = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    is_orphan = models.BooleanField(default=False)
    is_hafiz_ul_quran = models.BooleanField(default=False)
    hobbies_skills = models.CharField(max_length=255, blank=True)
    sports = models.CharField(max_length=255, blank=True)
    village = models.CharField(max_length=100, blank=True)
    district = models.CharField(max_length=100, blank=True)
    guardian = models.ForeignKey(Guardian, on_delete=models.PROTECT, related_name='students', null=True)
    previous_school = models.CharField(max_length=150, blank=True)
    character_certificate_received = models.BooleanField(default=False)
    character_certificate_file = models.FileField(upload_to='students/certificates/', blank=True, null=True)
    form_b_file = models.FileField('Form B scan', upload_to='students/docs/', blank=True, null=True)
    parent_cnic_file = models.FileField('Parent / guardian CNIC scan', upload_to='students/docs/', blank=True, null=True)
    parent_cnic_front = models.FileField(upload_to='students/docs/', blank=True, null=True)
    parent_cnic_back = models.FileField(upload_to='students/docs/', blank=True, null=True)
    domicile_file = models.FileField('Domicile scan', upload_to='students/docs/', blank=True, null=True)
    other_document_file = models.FileField('Other document', upload_to='students/docs/', blank=True, null=True)
    school_leaving_certificate_file = models.FileField(upload_to='students/docs/', blank=True, null=True)
    remarks = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StudentQuerySet.as_manager()

    class Meta:
        ordering = ['first_name', 'last_name', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=Q(status='Draft') | Q(date_of_birth__isnull=False, admission_date__isnull=False,
                                                admission_class__isnull=False, guardian__isnull=False),
                name='students_non_draft_requires_admission_details',
            ),
        ]

    @property
    def full_name(self):
        return f'{self.first_name} {self.last_name}'.strip()

    @property
    def initials(self):
        return f'{self.first_name[:1]}{self.last_name[:1]}'.upper()

    def save(self, *, force_insert=False, force_update=False, using=None, update_fields=None):
        self.form_b = normalize_identity(self.form_b)
        self.registration_no = self.registration_no.strip()
        using = using or router.db_for_write(type(self), instance=self)
        options = dict(force_insert=force_insert, force_update=force_update, using=using, update_fields=update_fields)
        if self.registration_no or (update_fields is not None and 'registration_no' not in update_fields):
            super().save(**options)
            return
        with transaction.atomic(using=using):
            lock_student_records(using)
            admitted = self._meta.get_field('admission_date').to_python(self.admission_date)
            self.registration_no = available_registration((admitted or timezone.localdate()).year, using)
            super().save(**options)

    def delete(self, using=None, keep_parents=False):
        raise ProtectedError('Use student status to archive student records.', [self])

    def __str__(self):
        return f'{self.full_name} ({self.registration_no})'


class AdmissionDraft(models.Model):
    student = models.OneToOneField(Student, on_delete=models.PROTECT, related_name='admission_draft')
    academic_year = models.ForeignKey('academics.AcademicYear', on_delete=models.PROTECT, null=True)
    data = models.JSONField(default=dict)
    completed_step = models.PositiveSmallIntegerField(default=0)
    discarded = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.student.registration_no


def configured_card_fee():
    value = SystemSettings.objects.filter(pk='CardFee').values_list('setting_value', flat=True).first()
    try:
        amount = Decimal(value or '100.00')
        if amount.is_finite() and 0 <= amount < Decimal('10000000000.00'):
            cents = amount.quantize(Decimal('0.01'))
            if amount == cents:
                return cents
    except InvalidOperation:
        pass
    return Decimal('100.00')


class AdmissionFeePlan(models.Model):
    student = models.OneToOneField(Student, on_delete=models.PROTECT, related_name='admission_fee_plan')
    admission_fee = models.DecimalField(max_digits=12, decimal_places=2)
    tuition_fee = models.DecimalField(max_digits=12, decimal_places=2)
    card_fee = models.DecimalField(max_digits=12, decimal_places=2, default=configured_card_fee)
    exam_fee = models.DecimalField(max_digits=12, decimal_places=2)
    concession_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    concession_reason = models.CharField(max_length=255, blank=True)

    @property
    def total_admission_fee(self):
        return self.admission_fee + self.tuition_fee + self.card_fee + self.exam_fee - self.concession_amount


class GuardianInteraction(models.Model):
    class Type(models.TextChoices):
        COMPLAINT = 'Complaint'
        VISIT = 'Visit'
        MEETING = 'Meeting'

    class Status(models.TextChoices):
        OPEN = 'Open'
        RESOLVED = 'Resolved'

    guardian = models.ForeignKey(Guardian, on_delete=models.PROTECT, related_name='interactions')
    student = models.ForeignKey(Student, on_delete=models.PROTECT, null=True, blank=True, related_name='interactions')
    interaction_type = models.CharField(max_length=12, choices=Type)
    interaction_date = models.DateField()
    details = models.TextField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-interaction_date', '-pk']

    def __str__(self):
        return f'{self.get_interaction_type_display()} with {self.guardian} on {self.interaction_date}'


class StudentEnrollment(models.Model):
    class Result(models.TextChoices):
        PENDING = 'Pending'
        PROMOTED = 'Promoted'
        DETAINED = 'Detained'
        LEFT = 'Left'

    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name='enrollments')
    academic_year = models.ForeignKey('academics.AcademicYear', on_delete=models.PROTECT, related_name='student_enrollments')
    school_class = models.ForeignKey('academics.SchoolClass', on_delete=models.PROTECT, related_name='student_enrollments')
    section = models.ForeignKey('academics.Section', on_delete=models.PROTECT, related_name='student_enrollments')
    roll_no = models.PositiveIntegerField('roll no.')
    result = models.CharField(max_length=10, choices=Result, default=Result.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['student', 'academic_year'], name='student_one_enrollment_per_year'),
            models.UniqueConstraint(fields=['academic_year', 'school_class', 'section', 'roll_no'],
                                    name='student_unique_section_roll'),
            models.CheckConstraint(condition=Q(roll_no__gte=1), name='student_positive_roll'),
        ]

    def clean(self):
        if self.section_id and self.school_class_id and self.section.school_class_id != self.school_class_id:
            raise ValidationError({'section': 'Select a section that belongs to the chosen class.'})

    def __str__(self):
        return f'{self.student} · {self.academic_year} · {self.roll_no}'


class StudentSibling(models.Model):
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name='sibling_links')
    sibling_student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name='linked_by_siblings')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['student', 'sibling_student'], name='student_unique_sibling_pair'),
            models.CheckConstraint(condition=~Q(student=F('sibling_student')), name='student_sibling_not_self'),
        ]

    def __str__(self):
        return f'{self.student} / {self.sibling_student}'


class StudentExit(models.Model):
    class Type(models.TextChoices):
        LEFT = 'Left'
        MIGRATED = 'Migrated'
        EXPELLED = 'Expelled'
        GRADUATED = 'Graduated'

    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name='exits')
    exit_date = models.DateField()
    exit_type = models.CharField(max_length=12, choices=Type)
    reason = models.TextField()
    new_school = models.CharField(max_length=150, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    transfer_cert_log = models.ForeignKey('documents.DocumentLog', on_delete=models.PROTECT, null=True, blank=True,
                                          related_name='student_exits')

    class Meta:
        ordering = ['-exit_date', '-pk']

    @property
    def student_status(self):
        return {self.Type.LEFT: Student.Status.LEFT, self.Type.MIGRATED: Student.Status.MIGRATED,
                self.Type.EXPELLED: Student.Status.LEFT, self.Type.GRADUATED: Student.Status.ALUMNI}[self.exit_type]

    def __str__(self):
        return f'{self.student} · {self.exit_type} · {self.exit_date}'


class SectionStaffAssignment(models.Model):
    academic_year = models.ForeignKey('academics.AcademicYear', on_delete=models.PROTECT)
    section = models.ForeignKey('academics.Section', on_delete=models.PROTECT)
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='assigned_sections')
    head = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='headed_sections')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['academic_year', 'section'],
                                               name='students_one_staff_assignment_per_section_year')]

    def __str__(self):
        return f'{self.academic_year} · {self.section}'
